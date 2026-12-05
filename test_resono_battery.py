# --- HIER STARTET DER NEUE CODE (Gesamte Datei test_resono_battery.py) ---
import json
import sys
import os

# Sicherstellen, dass resono.py aus dem gleichen Verzeichnis geladen werden kann
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import resono


def run_test_battery():
    print("============================================================")
    print("🚀 STARTE ISOLIERTE RESONO TEST-BATTERIE (DETERMINISTISCH)")
    print("============================================================\n")

    # =========================================================================
    # 1. TEST-BATTERIE 1: APEX 50K DREIZONEN-MODELL & PHASEN-RESONANZ
    # =========================================================================
    print("--- [BATTERIE 1] APEX 50K DREIZONEN-MODELL & PHASEN-RESONANZ ---")

    # Szenario 1.1: Grün - Evaluation (MNQ)
    acc_1_1 = {
        "account_id": "EVAL_1_1",
        "account_type": "evaluation",
        "current_balance": 50000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_1 = {"symbol": "MNQ", "stop_distance_points": 30.0, "point_value": 2.0}
    res_1_1 = resono.evaluate_account_risk(acc_1_1, sig_1_1)
    assert res_1_1["allowed"] is True, f"1.1 Fehler: allowed={res_1_1['allowed']}"
    assert res_1_1["status_code"] == "GREEN_FULL", f"1.1 Fehler: status_code={res_1_1['status_code']}"
    assert res_1_1["max_contracts"] == 2, f"1.1 Fehler: max_contracts={res_1_1['max_contracts']}"
    assert res_1_1["risk_buffer_usd"] == 2500.0, f"1.1 Fehler: risk_buffer_usd={res_1_1['risk_buffer_usd']}"
    print(f"  [OK] 1.1 Grün (Evaluation MNQ): Puffer=${res_1_1['risk_buffer_usd']} -> {res_1_1['max_contracts']} Kontrakte ({res_1_1['status_code']})")

    # Szenario 1.2: Grün - Evaluation MCL (Exakt Schwellenwert $1.500)
    acc_1_2 = {
        "account_id": "EVAL_1_2",
        "account_type": "evaluation",
        "current_balance": 49000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_2 = {"symbol": "MCL", "stop_distance_points": 0.40, "point_value": 100.0}
    res_1_2 = resono.evaluate_account_risk(acc_1_2, sig_1_2)
    assert res_1_2["allowed"] is True, f"1.2 Fehler: allowed={res_1_2['allowed']}"
    assert res_1_2["status_code"] == "GREEN_FULL", f"1.2 Fehler: status_code={res_1_2['status_code']}"
    assert res_1_2["max_contracts"] == 2, f"1.2 Fehler: max_contracts={res_1_2['max_contracts']}"
    assert res_1_2["risk_buffer_usd"] == 1500.0, f"1.2 Fehler: risk_buffer_usd={res_1_2['risk_buffer_usd']}"
    print(f"  [OK] 1.2 Grün (Evaluation MCL @ $1.500 Grenze): Puffer=${res_1_2['risk_buffer_usd']} -> {res_1_2['max_contracts']} Kontrakte ({res_1_2['status_code']})")

    # Szenario 1.3: Gelb - Schonmodus
    acc_1_3 = {
        "account_id": "EVAL_1_3",
        "account_type": "evaluation",
        "current_balance": 48600.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_3 = {"symbol": "MNQ", "stop_distance_points": 30.0, "point_value": 2.0}
    res_1_3 = resono.evaluate_account_risk(acc_1_3, sig_1_3)
    assert res_1_3["allowed"] is True, f"1.3 Fehler: allowed={res_1_3['allowed']}"
    assert res_1_3["status_code"] == "YELLOW_THROTTLED", f"1.3 Fehler: status_code={res_1_3['status_code']}"
    assert res_1_3["max_contracts"] == 1, f"1.3 Fehler: max_contracts={res_1_3['max_contracts']}"
    assert res_1_3["risk_buffer_usd"] == 1100.0, f"1.3 Fehler: risk_buffer_usd={res_1_3['risk_buffer_usd']}"
    print(f"  [OK] 1.3 Gelb (Schonmodus): Puffer=${res_1_3['risk_buffer_usd']} -> {res_1_3['max_contracts']} Kontrakt ({res_1_3['status_code']})")

    # Szenario 1.4: Rot - MCL Asset-Sperre
    acc_1_4 = {
        "account_id": "EVAL_1_4",
        "account_type": "evaluation",
        "current_balance": 48000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_4 = {"symbol": "MCL", "stop_distance_points": 0.40, "point_value": 100.0}
    res_1_4 = resono.evaluate_account_risk(acc_1_4, sig_1_4)
    assert res_1_4["allowed"] is False, f"1.4 Fehler: allowed={res_1_4['allowed']}"
    assert res_1_4["status_code"] == "MUTED_RED_ZONE", f"1.4 Fehler: status_code={res_1_4['status_code']}"
    assert res_1_4["max_contracts"] == 0, f"1.4 Fehler: max_contracts={res_1_4['max_contracts']}"
    assert res_1_4["risk_buffer_usd"] == 500.0, f"1.4 Fehler: risk_buffer_usd={res_1_4['risk_buffer_usd']}"
    print(f"  [OK] 1.4 Rot (MCL Red Zone): Puffer=${res_1_4['risk_buffer_usd']} -> {res_1_4['max_contracts']} Kontrakte ({res_1_4['status_code']})")

    # Szenario 1.5: Rot - MNQ Sniper-Reha erfolgreich
    acc_1_5 = {
        "account_id": "EVAL_1_5",
        "account_type": "evaluation",
        "current_balance": 48000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_5 = {"symbol": "MNQ", "stop_distance_points": 15.0, "point_value": 2.0, "score": 75.0}
    res_1_5 = resono.evaluate_account_risk(acc_1_5, sig_1_5)
    assert res_1_5["allowed"] is True, f"1.5 Fehler: allowed={res_1_5['allowed']}"
    assert res_1_5["status_code"] == "SNIPER_REHAB", f"1.5 Fehler: status_code={res_1_5['status_code']}"
    assert res_1_5["max_contracts"] == 1, f"1.5 Fehler: max_contracts={res_1_5['max_contracts']}"
    assert res_1_5["trade_risk_usd"] == 30.0, f"1.5 Fehler: trade_risk_usd={res_1_5['trade_risk_usd']}"
    print(f"  [OK] 1.5 Rot (MNQ Sniper-Reha): Puffer=${res_1_5['risk_buffer_usd']}, Risiko=${res_1_5['trade_risk_usd']} -> {res_1_5['max_contracts']} Kontrakt ({res_1_5['status_code']})")

    # Szenario 1.6: Rot - MNQ Risiko zu hoch
    acc_1_6 = {
        "account_id": "EVAL_1_6",
        "account_type": "evaluation",
        "current_balance": 48000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_6 = {"symbol": "MNQ", "stop_distance_points": 55.0, "point_value": 2.0, "score": 80.0}
    res_1_6 = resono.evaluate_account_risk(acc_1_6, sig_1_6)
    assert res_1_6["allowed"] is False, f"1.6 Fehler: allowed={res_1_6['allowed']}"
    assert res_1_6["status_code"] == "MUTED_RED_ZONE", f"1.6 Fehler: status_code={res_1_6['status_code']}"
    assert res_1_6["max_contracts"] == 0, f"1.6 Fehler: max_contracts={res_1_6['max_contracts']}"
    assert res_1_6["trade_risk_usd"] == 110.0, f"1.6 Fehler: trade_risk_usd={res_1_6['trade_risk_usd']}"
    print(f"  [OK] 1.6 Rot (MNQ Risiko zu hoch): Puffer=${res_1_6['risk_buffer_usd']}, Risiko=${res_1_6['trade_risk_usd']} -> Stumm ({res_1_6['status_code']})")

    # Szenario 1.7: PA-Festungsmodus (Balance $52.000 <= $53.100)
    acc_1_7 = {
        "account_id": "PA_1_7",
        "account_type": "funded_pa",
        "current_balance": 52000.0,
        "high_watermark": 52000.0,
        "has_open_position": False
    }
    sig_1_7 = {"symbol": "MNQ", "stop_distance_points": 30.0, "point_value": 2.0}
    res_1_7 = resono.evaluate_account_risk(acc_1_7, sig_1_7)
    assert res_1_7["allowed"] is True, f"1.7 Fehler: allowed={res_1_7['allowed']}"
    assert res_1_7["status_code"] == "GREEN_FULL", f"1.7 Fehler: status_code={res_1_7['status_code']}"
    assert res_1_7["max_contracts"] == 2, f"1.7 Fehler: max_contracts={res_1_7['max_contracts']}"
    print(f"  [OK] 1.7 PA-Festungsmodus ($52.000): Puffer=${res_1_7['risk_buffer_usd']} -> {res_1_7['max_contracts']} Kontrakte ({res_1_7['status_code']})")

    # Szenario 1.8: PA-Skalierung freigegeben (Balance $54.000 > $53.100 & KO-Lock bei $50.100)
    acc_1_8 = {
        "account_id": "PA_1_8",
        "account_type": "funded_pa",
        "current_balance": 54000.0,
        "high_watermark": 54000.0,
        "has_open_position": False
    }
    sig_1_8 = {"symbol": "MNQ", "stop_distance_points": 30.0, "point_value": 2.0}
    res_1_8 = resono.evaluate_account_risk(acc_1_8, sig_1_8)
    assert res_1_8["allowed"] is True, f"1.8 Fehler: allowed={res_1_8['allowed']}"
    assert res_1_8["status_code"] == "GREEN_FULL", f"1.8 Fehler: status_code={res_1_8['status_code']}"
    assert res_1_8["max_contracts"] == 2, f"1.8 Fehler: max_contracts={res_1_8['max_contracts']}"
    assert res_1_8["ko_threshold_usd"] == 50100.0, f"1.8 Fehler: ko_threshold_usd={res_1_8['ko_threshold_usd']}"
    print(f"  [OK] 1.8 PA-Skalierung ($54.000, Lock @ $50.100): Puffer=${res_1_8['risk_buffer_usd']} -> {res_1_8['max_contracts']} Kontrakte ({res_1_8['status_code']})")

    # Szenario 1.9: Kollisions-Veto (has_open_position=True)
    acc_1_9 = {
        "account_id": "EVAL_1_9",
        "account_type": "evaluation",
        "current_balance": 50000.0,
        "high_watermark": 50000.0,
        "has_open_position": True
    }
    sig_1_9 = {"symbol": "MNQ", "stop_distance_points": 30.0, "point_value": 2.0}
    res_1_9 = resono.evaluate_account_risk(acc_1_9, sig_1_9)
    assert res_1_9["allowed"] is False, f"1.9 Fehler: allowed={res_1_9['allowed']}"
    assert res_1_9["status_code"] == "VETO_OCCUPIED", f"1.9 Fehler: status_code={res_1_9['status_code']}"
    assert res_1_9["max_contracts"] == 0, f"1.9 Fehler: max_contracts={res_1_9['max_contracts']}"
    print(f"  [OK] 1.9 Kollisions-Veto (Offener Trade): allowed={res_1_9['allowed']} ({res_1_9['status_code']})\n")

    # Szenario 1.10: Whitelist-Veto (Apex Gold / MGC)
    acc_1_10 = {
        "account_id": "EVAL_1_10",
        "account_type": "evaluation",
        "current_balance": 50000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    sig_1_10 = {"symbol": "MGC", "stop_distance_points": 21.60, "point_value": 10.0}
    res_1_10 = resono.evaluate_account_risk(acc_1_10, sig_1_10)
    assert res_1_10["allowed"] is False, f"1.10 Fehler: allowed={res_1_10['allowed']}"
    assert res_1_10["status_code"] == "UNAUTHORIZED_PROP_ASSET", f"1.10 Fehler: status_code={res_1_10['status_code']}"
    assert res_1_10["max_contracts"] == 0, f"1.10 Fehler: max_contracts={res_1_10['max_contracts']}"
    assert res_1_10["zone"] == "RED", f"1.10 Fehler: zone={res_1_10['zone']}"
    print("  [OK] 1.10 Whitelist-Veto (MGC Gold): allowed=False (UNAUTHORIZED_PROP_ASSET)\n")

    # =========================================================================
    # 2. TEST-BATTERIE 2: FLOTTEN-ALLOKATION & KOLLISIONSAUFLÖSUNG
    # =========================================================================
    print("--- [BATTERIE 2] FLOTTEN-ALLOKATION & KOLLISIONSAUFLÖSUNG (evaluate_fleet) ---")

    fleet_accounts = [
        {"account_id": "Acc_1_Green", "account_type": "evaluation", "current_balance": 50000.0, "high_watermark": 50000.0, "has_open_position": False},
        {"account_id": "Acc_2_Yellow", "account_type": "evaluation", "current_balance": 48800.0, "high_watermark": 50000.0, "has_open_position": False},
        {"account_id": "Acc_3_Red", "account_type": "evaluation", "current_balance": 48000.0, "high_watermark": 50000.0, "has_open_position": False},
        {"account_id": "Acc_4_Occupied", "account_type": "funded_pa", "current_balance": 50500.0, "high_watermark": 50500.0, "has_open_position": True}
    ]

    fleet_signals = [
        {"symbol": "MCL", "master_score": 68.0, "stop_distance_points": 0.40, "point_value": 100.0},
        {"symbol": "MNQ", "master_score": 75.0, "stop_distance_points": 15.0, "point_value": 2.0}
    ]

    # Vorab Plateau-Distanzen verifizieren
    dist_mcl = resono.calculate_plateau_distance("MCL", 68.0)
    dist_mnq = resono.calculate_plateau_distance("MNQ", 75.0)
    assert dist_mcl == 0.0, f"Plateau-Distanz MCL fehlerhaft: {dist_mcl}"
    assert dist_mnq == 15.0, f"Plateau-Distanz MNQ fehlerhaft: {dist_mnq}"
    print(f"  [OK] Plateau-Priorisierung: MCL Distanz={dist_mcl} (Prio 1) vor MNQ Distanz={dist_mnq} (Prio 2)")

    fleet_res = resono.evaluate_fleet(fleet_accounts, fleet_signals)
    summary = fleet_res["fleet_summary"]
    allocs = {a["account_id"]: a for a in fleet_res["allocations"]}

    # Einzelkonten-Prüfung
    assert allocs["Acc_1_Green"]["allocated_symbol"] == "MCL"
    assert allocs["Acc_1_Green"]["max_contracts"] == 2
    assert allocs["Acc_1_Green"]["status_code"] == "GREEN_FULL"

    assert allocs["Acc_2_Yellow"]["allocated_symbol"] == "MCL"
    assert allocs["Acc_2_Yellow"]["max_contracts"] == 1
    assert allocs["Acc_2_Yellow"]["status_code"] == "YELLOW_THROTTLED"

    assert allocs["Acc_3_Red"]["allocated_symbol"] == "MNQ"
    assert allocs["Acc_3_Red"]["max_contracts"] == 1
    assert allocs["Acc_3_Red"]["status_code"] == "SNIPER_REHAB"

    assert allocs["Acc_4_Occupied"]["allocated_symbol"] is None
    assert allocs["Acc_4_Occupied"]["max_contracts"] == 0
    assert allocs["Acc_4_Occupied"]["status_code"] == "VETO_OCCUPIED"

    # Summenprüfung
    assert summary["total_accounts"] == 4, f"total_accounts={summary['total_accounts']}"
    assert summary["approved_accounts"] == 1, f"approved_accounts={summary['approved_accounts']}"
    assert summary["throttled_accounts"] == 2, f"throttled_accounts={summary['throttled_accounts']}"
    assert summary["muted_accounts"] == 1, f"muted_accounts={summary['muted_accounts']}"

    print(f"  [OK] Acc 1 (Grün):   -> {allocs['Acc_1_Green']['allocated_symbol']} ({allocs['Acc_1_Green']['max_contracts']} Kontrakte, {allocs['Acc_1_Green']['status_code']})")
    print(f"  [OK] Acc 2 (Gelb):   -> {allocs['Acc_2_Yellow']['allocated_symbol']} ({allocs['Acc_2_Yellow']['max_contracts']} Kontrakt, {allocs['Acc_2_Yellow']['status_code']})")
    print(f"  [OK] Acc 3 (Rot):    -> MCL blockiert, Fallback auf {allocs['Acc_3_Red']['allocated_symbol']} ({allocs['Acc_3_Red']['max_contracts']} Kontrakt, {allocs['Acc_3_Red']['status_code']})")
    print(f"  [OK] Acc 4 (Belegt): -> {allocs['Acc_4_Occupied']['allocated_symbol']} ({allocs['Acc_4_Occupied']['status_code']})")
    print(f"  [OK] Fleet Summary:  approved={summary['approved_accounts']}, throttled={summary['throttled_accounts']}, muted={summary['muted_accounts']}, total_risk=${summary['total_risk_usd']:.2f}\n")

    # =========================================================================
    # 3. TEST-BATTERIE 3: FTMO FOREX FLASCHENHALS-PUFFER (evaluate_ftmo_risk)
    # =========================================================================
    print("--- [BATTERIE 3] FTMO FOREX FLASCHENHALS-PUFFER (evaluate_ftmo_risk) ---")

    # Szenario 3.1: Voller Tages- und Gesamtpuffer (100k Konto, Stop 35 Pips GBPUSD)
    ftmo_acc_3_1 = {
        "initial_balance": 100000.0,
        "day_start_balance": 100000.0,
        "current_balance": 100000.0,
        "has_open_position": False
    }
    ftmo_sig_3_1 = {"symbol": "GBPUSD=X", "sl_pips": 35.0, "point_value": 100000.0, "score": 65.0}
    res_3_1 = resono.evaluate_ftmo_risk(ftmo_acc_3_1, ftmo_sig_3_1)
    assert res_3_1["zone"] == "GREEN", f"3.1 Fehler: zone={res_3_1['zone']}"
    assert res_3_1["allowed"] is True, f"3.1 Fehler: allowed={res_3_1['allowed']}"
    assert res_3_1["status_code"] == "GREEN_FULL", f"3.1 Fehler: status_code={res_3_1['status_code']}"
    assert res_3_1["effective_buffer"] == 5000.0, f"3.1 Fehler: effective_buffer={res_3_1['effective_buffer']}"
    assert res_3_1["allocated_risk_usd"] == 250.0, f"3.1 Fehler: allocated_risk_usd={res_3_1['allocated_risk_usd']}"
    assert res_3_1["max_lots"] == 0.71, f"3.1 Fehler: max_lots={res_3_1['max_lots']}"
    print(f"  [OK] 3.1 FTMO Grün (100k voll): Eff. Puffer=${res_3_1['effective_buffer']} -> Budget=${res_3_1['allocated_risk_usd']} (5.0%) -> {res_3_1['max_lots']} Lots")

    # Szenario 3.2: Flaschenhals-Prüfung (Gesamtdrawdown schlägt Tagespuffer)
    # Initial $100k, Day-Start $91.500 (Tagespuffer $5.000), Balance $91.500 (Max-DD-Puffer über $90k ist nur $1.500)
    ftmo_acc_3_2 = {
        "initial_balance": 100000.0,
        "day_start_balance": 91500.0,
        "current_balance": 91500.0,
        "has_open_position": False
    }
    ftmo_sig_3_2 = {"symbol": "GBPUSD=X", "sl_pips": 35.0, "point_value": 100000.0, "score": 50.0}
    res_3_2 = resono.evaluate_ftmo_risk(ftmo_acc_3_2, ftmo_sig_3_2)
    assert res_3_2["effective_buffer"] == 1500.0, f"3.2 Fehler: effective_buffer={res_3_2['effective_buffer']}"
    assert res_3_2["zone"] == "YELLOW" or res_3_2["zone"] == "RED", f"3.2 Fehler: zone={res_3_2['zone']}"
    # Hinweis: Daily Limit bei 100k ist $5.000. 30% von $5.000 = $1.500.
    # Um strikt < 30% ($1.500) für Rote Zone oder exakt die Flaschenhals-Drosselung zu zeigen, prüfen wir zusätzlich $91.400 ($1.400 < $1.500):
    ftmo_acc_3_2_red = {
        "initial_balance": 100000.0,
        "day_start_balance": 91400.0,
        "current_balance": 91400.0,
        "has_open_position": False
    }
    res_3_2_red = resono.evaluate_ftmo_risk(ftmo_acc_3_2_red, ftmo_sig_3_2)
    assert res_3_2_red["effective_buffer"] == 1400.0, f"3.2b Fehler: effective_buffer={res_3_2_red['effective_buffer']}"
    assert res_3_2_red["zone"] == "RED", f"3.2b Fehler: zone={res_3_2_red['zone']}"
    print(f"  [OK] 3.2 Flaschenhals-Schutz: Tagespuffer=$5.000, aber Max-DD-Restpuffer=${res_3_2['effective_buffer']} (bzw. $1.400 -> Zone={res_3_2_red['zone']}) greift!\n")

    # Szenario 3.3: FTMO USD/JPY (Quote JPY Skalierung)
    ftmo_acc_3_3 = {
        "initial_balance": 100000.0,
        "day_start_balance": 100000.0,
        "current_balance": 100000.0,
        "has_open_position": False
    }
    ftmo_sig_3_3 = {"symbol": "USDJPY=X", "stop_loss_distance": 0.0032258, "point_value": 100000.0, "score": 65.0}
    res_3_3 = resono.evaluate_ftmo_risk(ftmo_acc_3_3, ftmo_sig_3_3)
    assert res_3_3["zone"] == "GREEN", f"3.3 Fehler: zone={res_3_3['zone']}"
    assert res_3_3["allowed"] is True, f"3.3 Fehler: allowed={res_3_3['allowed']}"
    assert res_3_3["status_code"] == "GREEN_FULL", f"3.3 Fehler: status_code={res_3_3['status_code']}"
    assert res_3_3["max_lots"] == 0.77, f"3.3 Fehler: max_lots={res_3_3['max_lots']}"
    print("  [OK] 3.3 FTMO USD/JPY (Quote JPY Skalierung): Eff. Puffer=$5000.0 -> 0.77 Lots (GREEN_FULL)\n")

    # Szenario 3.4: Proportionaler Hebeldeckel bei engem 2,5-Pip-Stop
    ftmo_sig_3_4 = {"symbol": "EURUSD=X", "stop_distance_points": 0.00025, "point_value": 100000.0, "score": 75.0}

    ftmo_acc_3_4_80k = {
        "start_cap": 80000.0,
        "current_balance": 80324.79,
        "daily_buffer": 4000.0,
        "max_dd_buffer": 8000.0,
        "has_open_position": False
    }
    res_3_4_80k = resono.evaluate_ftmo_risk(ftmo_acc_3_4_80k, ftmo_sig_3_4)
    assert res_3_4_80k["allowed"] is True, f"3.4a Fehler: allowed={res_3_4_80k['allowed']}"
    assert res_3_4_80k["status_code"] == "GREEN_FULL", f"3.4a Fehler: status_code={res_3_4_80k['status_code']}"
    assert res_3_4_80k["max_lots"] == 5.33, f"3.4a Fehler: max_lots={res_3_4_80k['max_lots']}"
    assert "5.33 Lots" in res_3_4_80k["ui_reason"], f"3.4a Fehler: ui_reason={res_3_4_80k['ui_reason']}"

    ftmo_acc_3_4_100k = {
        "initial_balance": 100000.0,
        "day_start_balance": 100000.0,
        "current_balance": 100000.0,
        "has_open_position": False
    }
    res_3_4_100k = resono.evaluate_ftmo_risk(ftmo_acc_3_4_100k, ftmo_sig_3_4)
    assert res_3_4_100k["allowed"] is True, f"3.4b Fehler: allowed={res_3_4_100k['allowed']}"
    assert res_3_4_100k["max_lots"] == 6.66, f"3.4b Fehler: max_lots={res_3_4_100k['max_lots']}"
    assert "6.66 Lots" in res_3_4_100k["ui_reason"], f"3.4b Fehler: ui_reason={res_3_4_100k['ui_reason']}"

    ftmo_acc_3_4_400k = {
        "initial_balance": 400000.0,
        "day_start_balance": 400000.0,
        "current_balance": 400000.0,
        "has_open_position": False
    }
    res_3_4_400k = resono.evaluate_ftmo_risk(ftmo_acc_3_4_400k, ftmo_sig_3_4)
    assert res_3_4_400k["allowed"] is True, f"3.4c Fehler: allowed={res_3_4_400k['allowed']}"
    assert res_3_4_400k["max_lots"] == 26.66, f"3.4c Fehler: max_lots={res_3_4_400k['max_lots']}"
    assert "26.66 Lots" in res_3_4_400k["ui_reason"], f"3.4c Fehler: ui_reason={res_3_4_400k['ui_reason']}"

    ftmo_acc_3_4_override = dict(ftmo_acc_3_4_100k, max_lots_cap=3.50)
    res_3_4_override = resono.evaluate_ftmo_risk(ftmo_acc_3_4_override, ftmo_sig_3_4)
    assert res_3_4_override["allowed"] is True, f"3.4d Fehler: allowed={res_3_4_override['allowed']}"
    assert res_3_4_override["max_lots"] == 3.50, f"3.4d Fehler: max_lots={res_3_4_override['max_lots']}"
    assert "3.50 Lots" in res_3_4_override["ui_reason"], f"3.4d Fehler: ui_reason={res_3_4_override['ui_reason']}"

    print("  [OK] 3.4 Proportionaler Hebeldeckel: 80k=5.33 | 100k=6.66 | 400k=26.66 | Override=3.50 Lots\n")

    # =========================================================================
    # 4. TEST-BATTERIE 4: FTMO FOREX SNIPER-REHABILITATION IN DER ROTEN ZONE
    # =========================================================================
    print("--- [BATTERIE 4] FTMO FOREX SNIPER-REHABILITATION IN DER ROTEN ZONE ---")

    # Szenario 4.1: Rote Zone mit schwachem Setup (Buffer $1.200, Score 45.0 < 60)
    ftmo_acc_4_1 = {
        "account_size": 100000.0,
        "current_balance": 96200.0,
        "daily_loss_limit": 5000.0,
        "daily_buffer": 1200.0,
        "has_open_position": False
    }
    ftmo_sig_4_1 = {"symbol": "EURUSD=X", "sl_pips": 25.0, "point_value": 100000.0, "score": 45.0}
    res_4_1 = resono.evaluate_ftmo_risk(ftmo_acc_4_1, ftmo_sig_4_1)
    assert res_4_1["zone"] == "RED", f"4.1 Fehler: zone={res_4_1['zone']}"
    assert res_4_1["allowed"] is False, f"4.1 Fehler: allowed={res_4_1['allowed']}"
    assert res_4_1["status_code"] == "MUTED_RED_ZONE", f"4.1 Fehler: status_code={res_4_1['status_code']}"
    assert res_4_1["max_lots"] == 0.0, f"4.1 Fehler: max_lots={res_4_1['max_lots']}"
    print(f"  [OK] 4.1 Rote Zone (Schwaches Setup, Score 45): allowed={res_4_1['allowed']}, status={res_4_1['status_code']}, Lots={res_4_1['max_lots']}")

    # Szenario 4.2: Rote Zone mit A+-Setup & Reha-Freigabe (Buffer $1.200, Score 72.0 >= 60, Stop 25 Pips)
    ftmo_acc_4_2 = {
        "account_size": 100000.0,
        "current_balance": 96200.0,
        "daily_loss_limit": 5000.0,
        "daily_buffer": 1200.0,
        "has_open_position": False
    }
    ftmo_sig_4_2 = {"symbol": "EURUSD=X", "sl_pips": 25.0, "point_value": 100000.0, "score": 72.0}
    res_4_2 = resono.evaluate_ftmo_risk(ftmo_acc_4_2, ftmo_sig_4_2)
    assert res_4_2["zone"] == "RED", f"4.2 Fehler: zone={res_4_2['zone']}"
    assert res_4_2["allowed"] is True, f"4.2 Fehler: allowed={res_4_2['allowed']}"
    assert res_4_2["status_code"] == "SNIPER_REHAB", f"4.2 Fehler: status_code={res_4_2['status_code']}"
    assert res_4_2["allocated_risk_usd"] == 12.0, f"4.2 Fehler: allocated_risk_usd={res_4_2['allocated_risk_usd']}"
    assert res_4_2["max_lots"] == 0.04, f"4.2 Fehler: max_lots={res_4_2['max_lots']}"
    print(f"  [OK] 4.2 Rote Zone (A+ Setup, Score 72): allowed={res_4_2['allowed']}, status={res_4_2['status_code']}, Budget=${res_4_2['allocated_risk_usd']}, Lots={res_4_2['max_lots']}")

    # Szenario 4.3: Rote Zone mit verbranntem Puffer < $50 (Buffer $35.0, Score 75.0)
    ftmo_acc_4_3 = {
        "account_size": 100000.0,
        "current_balance": 95035.0,
        "daily_loss_limit": 5000.0,
        "daily_buffer": 35.0,
        "has_open_position": False
    }
    ftmo_sig_4_3 = {"symbol": "EURUSD=X", "sl_pips": 25.0, "point_value": 100000.0, "score": 75.0}
    res_4_3 = resono.evaluate_ftmo_risk(ftmo_acc_4_3, ftmo_sig_4_3)
    assert res_4_3["zone"] == "RED", f"4.3 Fehler: zone={res_4_3['zone']}"
    assert res_4_3["allowed"] is False, f"4.3 Fehler: allowed={res_4_3['allowed']}"
    assert res_4_3["status_code"] == "MUTED_RED_ZONE", f"4.3 Fehler: status_code={res_4_3['status_code']}"
    assert res_4_3["max_lots"] == 0.0, f"4.3 Fehler: max_lots={res_4_3['max_lots']}"
    print(f"  [OK] 4.3 Rote Zone (Puffer $35 < $50 Notbremse): allowed={res_4_3['allowed']}, status={res_4_3['status_code']}, Lots={res_4_3['max_lots']}\n")

    # =========================================================================
    # 5. TEST-BATTERIE 5: EOD-FUTURES (MFFU / TRADEIFY) — DYNAMIK & GANGSCHALTUNG
    # =========================================================================
    print("--- [BATTERIE 5] EOD-FUTURES (DYNAMISCH, GANGSCHALTUNG & BELEGUNGS-DECKEL) ---")

    # Szenario 5.1: Frisches 100k EOD Konto (daily_loss_limit=0.0 -> kein Div/0, EVAL_TURBO $350)
    eod_5_1 = {
        "account_id": "MFFU_100K_EVAL",
        "account_type": "eod_futures",
        "account_size": 100000.0,
        "current_balance": 100000.0,
        "high_watermark": 100000.0,
        "daily_loss_limit": 0.0,
        "has_open_position": False
    }
    res_5_1 = resono.evaluate_account_risk(eod_5_1, {"symbol": "MNQ", "stop_distance_points": 50.0})
    assert res_5_1["allowed"] is True, f"5.1 Fehler: allowed={res_5_1['allowed']}"
    assert res_5_1["status_code"] == "GREEN_FULL", f"5.1 Fehler: status_code={res_5_1['status_code']}"
    assert res_5_1["max_contracts"] == 3, f"5.1 Fehler: max_contracts={res_5_1['max_contracts']}"
    assert res_5_1["risk_buffer_usd"] == 3000.0, f"5.1 Fehler: risk_buffer_usd={res_5_1['risk_buffer_usd']}"
    assert "EVAL_TURBO" in res_5_1["ui_reason"] and "350.00" in res_5_1["ui_reason"], f"5.1 Fehler: {res_5_1['ui_reason']}"
    print(f"  [OK] 5.1 100k EOD EVAL_TURBO (daily_loss=0.0): Puffer=${res_5_1['risk_buffer_usd']} -> {res_5_1['max_contracts']} MNQ ({res_5_1['status_code']})")

    # Szenario 5.2: Dynamische Skalierung auf 50k EOD (3% DD = $1.500 | EVAL_TURBO $175 | FUNDED_SHIELD $125)
    eod_5_2_eval = {
        "account_id": "MFFU_50K_EVAL",
        "account_type": "eod_futures",
        "account_size": 50000.0,
        "current_balance": 50000.0,
        "high_watermark": 50000.0,
        "has_open_position": False
    }
    res_5_2a = resono.evaluate_account_risk(eod_5_2_eval, {"symbol": "MGC", "stop_distance_points": 17.5})
    assert res_5_2a["allowed"] is True and res_5_2a["risk_buffer_usd"] == 1500.0, f"5.2a Fehler: {res_5_2a}"
    assert "EVAL_TURBO" in res_5_2a["ui_reason"] and "175.00" in res_5_2a["ui_reason"], f"5.2a Fehler: {res_5_2a['ui_reason']}"

    eod_5_2_funded = dict(eod_5_2_eval, account_id="MFFU_50K_PA", name="MFFU 50k Funded")
    res_5_2b = resono.evaluate_account_risk(eod_5_2_funded, {"symbol": "MNQ", "stop_distance_points": 62.5})
    res_5_2c = resono.evaluate_account_risk(eod_5_2_funded, {"symbol": "MGC", "stop_distance_points": 13.0})
    assert res_5_2b["allowed"] is True and "FUNDED_SHIELD" in res_5_2b["ui_reason"] and "125.00" in res_5_2b["ui_reason"], f"5.2b Fehler: {res_5_2b}"
    assert res_5_2c["allowed"] is False and res_5_2c["status_code"] == "SL_TOO_WIDE", f"5.2c Fehler: {res_5_2c}"
    print("  [OK] 5.2 50k EOD Skalierung: DD=$1500.0 | EVAL_TURBO=$175 | FUNDED_SHIELD=$125 (MGC 13.0 -> SL_TOO_WIDE)")

    # Szenario 5.3: 4er-Kader am exakten Stop-Deckel im FUNDED_SHIELD ($250) + Überschreitung (MGC 26.0)
    eod_5_3_funded = dict(eod_5_1, account_id="MFFU_100K_PA", name="MFFU 100k Funded")
    for k_sym, k_sl, exp_risk in [("6E=F", 0.0160, 200.0), ("GC=F", 25.0, 250.0), ("CL=F", 2.50, 250.0), ("NQ=F", 62.5, 125.0)]:
        r_k = resono.evaluate_account_risk(eod_5_3_funded, {"symbol": k_sym, "stop_distance_points": k_sl})
        assert r_k["allowed"] is True and r_k["status_code"] == "GREEN_FULL", f"5.3 Fehler {k_sym}: {r_k}"
        assert r_k["trade_risk_usd"] == exp_risk and r_k["max_contracts"] >= 1, f"5.3 Risiko {k_sym}: {r_k}"
        assert r_k["max_contracts"] * r_k["trade_risk_usd"] <= 250.0, f"5.3 Gesamtrisiko {k_sym}: {r_k}"
    res_5_3_over = resono.evaluate_account_risk(eod_5_3_funded, {"symbol": "MGC", "stop_distance_points": 26.0})
    assert res_5_3_over["allowed"] is False and res_5_3_over["status_code"] == "SL_TOO_WIDE", f"5.3 Over Fehler: {res_5_3_over}"
    print("  [OK] 5.3 4er-Kader am Stop-Deckel (6E/GC/CL/NQ) im FUNDED_SHIELD ($250): 4/4 frei, MGC 26.0 -> SL_TOO_WIDE")

    # Szenario 5.4: Auto-Gangwechsel ab KO-Floor-Freeze (HWM $103.100 -> KO-Floor $100.100 -> FUNDED_SHIELD)
    eod_5_4_freeze = {
        "account_id": "MFFU_100K_EVAL",
        "account_type": "eod_futures",
        "account_size": 100000.0,
        "current_balance": 103100.0,
        "high_watermark": 103100.0,
        "has_open_position": False
    }
    res_5_4a = resono.evaluate_account_risk(eod_5_4_freeze, {"symbol": "MGC", "stop_distance_points": 25.0})
    res_5_4b = resono.evaluate_account_risk(eod_5_4_freeze, {"symbol": "MGC", "stop_distance_points": 26.0})
    assert res_5_4a["allowed"] is True and res_5_4a["ko_threshold_usd"] == 100100.0, f"5.4a Fehler: {res_5_4a}"
    assert "FUNDED_SHIELD" in res_5_4a["ui_reason"] and "250.00" in res_5_4a["ui_reason"], f"5.4a Gang: {res_5_4a['ui_reason']}"
    assert res_5_4b["allowed"] is False and res_5_4b["status_code"] == "SL_TOO_WIDE", f"5.4b Fehler: {res_5_4b}"
    print("  [OK] 5.4 Auto-Gangwechsel @ HWM $103.100 (KO-Floor $100.100): FUNDED_SHIELD ($250) aktiv")

    # Szenario 5.5: Gelbe Zone (halbiertes Risiko, Cap=1) & Rote Zone + Sniper-Reha
    eod_5_5_yel = dict(eod_5_1, current_balance=98500.0, high_watermark=100000.0)
    res_5_5_yel_ok = resono.evaluate_account_risk(eod_5_5_yel, {"symbol": "MNQ", "stop_distance_points": 87.5})
    res_5_5_yel_no = resono.evaluate_account_risk(eod_5_5_yel, {"symbol": "MNQ", "stop_distance_points": 88.0})
    assert res_5_5_yel_ok["allowed"] is True and res_5_5_yel_ok["status_code"] == "YELLOW_THROTTLED" and res_5_5_yel_ok["max_contracts"] == 1, f"5.5 Gelb OK: {res_5_5_yel_ok}"
    assert res_5_5_yel_no["allowed"] is False and res_5_5_yel_no["status_code"] == "SL_TOO_WIDE", f"5.5 Gelb Wide: {res_5_5_yel_no}"

    eod_5_5_red = dict(eod_5_1, current_balance=97750.0, high_watermark=100000.0)
    res_5_5_red_mute = resono.evaluate_account_risk(eod_5_5_red, {"symbol": "MNQ", "stop_distance_points": 50.0, "score": 70.0})
    res_5_5_red_snip = resono.evaluate_account_risk(eod_5_5_red, {"symbol": "MNQ", "stop_distance_points": 75.0, "score": 80.0})
    assert res_5_5_red_mute["allowed"] is False and res_5_5_red_mute["status_code"] == "MUTED_RED_ZONE", f"5.5 Rot Mute: {res_5_5_red_mute}"
    assert res_5_5_red_snip["allowed"] is True and res_5_5_red_snip["status_code"] == "SNIPER_REHAB" and res_5_5_red_snip["max_contracts"] == 1, f"5.5 Rot Sniper: {res_5_5_red_snip}"
    print("  [OK] 5.5 Gelbe Zone (Cap=1, 50% Risiko) & Rote Zone (MUTED_RED_ZONE vs. SNIPER_REHAB)")

    # Szenario 5.6: Belegungs-Deckel (max. 2 Futures, max. 1 pro Asset) & Whitelist (MES gesperrt)
    eod_5_6_one = dict(eod_5_1, has_open_position=True, open_positions_count=1, open_symbols=["MNQ"])
    res_5_6_ok = resono.evaluate_account_risk(eod_5_6_one, {"symbol": "M6E", "stop_distance_points": 0.0120})
    res_5_6_same = resono.evaluate_account_risk(eod_5_6_one, {"symbol": "NQ=F", "stop_distance_points": 40.0})
    eod_5_6_two = dict(eod_5_1, has_open_position=True, open_positions_count=2, open_symbols=["MNQ", "MGC"])
    res_5_6_full = resono.evaluate_account_risk(eod_5_6_two, {"symbol": "MCL", "stop_distance_points": 1.50})
    res_5_6_mes = resono.evaluate_account_risk(eod_5_1, {"symbol": "MES", "stop_distance_points": 10.0, "point_value": 5.0})
    assert res_5_6_ok["allowed"] is True, f"5.6 1 offen -> 2. Asset: {res_5_6_ok}"
    assert res_5_6_same["allowed"] is False and res_5_6_same["status_code"] == "VETO_OCCUPIED", f"5.6 Same-Asset: {res_5_6_same}"
    assert res_5_6_full["allowed"] is False and res_5_6_full["status_code"] == "VETO_OCCUPIED", f"5.6 2 offen: {res_5_6_full}"
    assert res_5_6_mes["allowed"] is False and res_5_6_mes["status_code"] == "UNAUTHORIZED_PROP_ASSET", f"5.6 MES: {res_5_6_mes}"
    print("  [OK] 5.6 Belegungs-Deckel (max. 2 Futures, 1 pro Asset) & Whitelist (MES -> UNAUTHORIZED_PROP_ASSET)")

    # Szenario 5.7: Plateau-Korridore MGC/M6E (65-75) & point_value=0.0 Schutz (Veto Stufe 3)
    assert resono.calculate_plateau_distance("MGC", 70.0) == 0.0 and resono.calculate_plateau_distance("M6E", 65.0) == 0.0
    assert resono.calculate_plateau_distance("M6E", 80.0) == 5.0
    res_5_7_pv0 = resono.evaluate_account_risk(eod_5_1, {"symbol": "M6E", "stop_distance_points": 0.0100, "point_value": 0.0})
    assert res_5_7_pv0["allowed"] is False and res_5_7_pv0["status_code"] == "INVALID_SL_DISTANCE", f"5.7 PV=0: {res_5_7_pv0}"
    print("  [OK] 5.7 Plateau-Korridore (MGC/M6E: 65-75) & point_value=0.0 Schutz (INVALID_SL_DISTANCE)\n")

    # =========================================================================
    # 6. TEST-BATTERIE 6: DARWINEX (D-SCORE FIX-RISIKO, CFD-TICKWERTE & KLUMPENRISIKO-GUARD)
    # =========================================================================
    print("--- [BATTERIE 6] DARWINEX (D-SCORE FIX-RISIKO, CFD-TICKWERTE & KLUMPENRISIKO-GUARD) ---")

    # Szenario 6.1: Konstantes Fix-Risiko für den D-Score (ohne Puffer-Halbierung)
    dwx_6_1_fresh = {
        "account_id": "DARWIN_100K",
        "account_type": "darwinex",
        "account_size": 100000.0,
        "current_balance": 100000.0,
        "fixed_risk_pct": 0.005,
    }
    dwx_6_1_dd = dict(dwx_6_1_fresh, current_balance=95500.0)
    dwx_sig_6_1 = {"symbol": "EURUSD=X", "stop_distance_points": 0.0020, "point_value": 100000.0}
    res_6_1a = resono.evaluate_ftmo_risk(dwx_6_1_fresh, dwx_sig_6_1)
    res_6_1b = resono.evaluate_ftmo_risk(dwx_6_1_dd, dwx_sig_6_1)
    assert res_6_1a["allowed"] is True and res_6_1a["zone"] == "GREEN", f"6.1a Fehler: {res_6_1a}"
    assert res_6_1a["status_code"] == "GREEN_FULL" and res_6_1a["allocated_risk_usd"] == 500.0 and res_6_1a["max_lots"] == 2.5, f"6.1a Fehler: {res_6_1a}"
    assert res_6_1b["allowed"] is True and res_6_1b["zone"] == "GREEN", f"6.1b Fehler: {res_6_1b}"
    assert res_6_1b["status_code"] == "GREEN_FULL" and res_6_1b["allocated_risk_usd"] == 500.0 and res_6_1b["max_lots"] == 2.5, f"6.1b Fehler: {res_6_1b}"
    print(f"  [OK] 6.1 Fix-Risiko (D-Score konstant): 100k={res_6_1a['max_lots']} Lots & 95.5k={res_6_1b['max_lots']} Lots (Budget=${res_6_1a['allocated_risk_usd']:.1f}, GREEN_FULL)")

    # Szenario 6.2: CFD-Sizing über Live-Tickwerte (ohne "/10000"-Falle) & Schrittweiten-Deckel
    res_6_2_xau = resono.evaluate_ftmo_risk(
        dwx_6_1_fresh,
        {
            "symbol": "XAUUSD",
            "stop_distance_points": 12.5,
            "trade_tick_size": 0.01,
            "trade_tick_value": 1.0,
            "volume_min": 0.01,
            "volume_step": 0.01,
        },
    )
    assert res_6_2_xau["allowed"] is True and res_6_2_xau["status_code"] == "GREEN_FULL" and res_6_2_xau["max_lots"] == 0.4, f"6.2 XAU Fehler: {res_6_2_xau}"

    res_6_2_ndx = resono.evaluate_ftmo_risk(
        dwx_6_1_fresh,
        {
            "symbol": "NDX",
            "stop_distance_points": 50.0,
            "trade_tick_size": 0.01,
            "trade_tick_value": 0.01,
            "volume_min": 0.1,
            "volume_step": 0.1,
        },
    )
    assert res_6_2_ndx["allowed"] is True and res_6_2_ndx["status_code"] == "GREEN_FULL" and res_6_2_ndx["max_lots"] == 6.6, f"6.2 NDX Fehler: {res_6_2_ndx}"
    print(f"  [OK] 6.2 CFD-Live-Tickwerte & volume_step-Deckel: XAUUSD={res_6_2_xau['max_lots']} Lots (keine /10000-Falle) | NDX={res_6_2_ndx['max_lots']} Lots (step=0.1)")

    # Szenario 6.3: Same-Symbol-Sperre & Globaler 3-Positions-Deckel
    dwx_6_3_two = dict(
        dwx_6_1_fresh,
        open_positions=[
            {"symbol": "EURUSD.pro", "direction": "LONG"},
            {"symbol": "XTIUSD", "direction": "LONG"},
        ],
    )
    res_6_3_dup = resono.evaluate_ftmo_risk(dwx_6_3_two, {"symbol": "EURUSD=X", "direction": "LONG", "stop_distance_points": 0.0020})
    res_6_3_ndx = resono.evaluate_ftmo_risk(dwx_6_3_two, {"symbol": "NDX", "direction": "LONG", "stop_distance_points": 50.0, "point_value": 1.0})
    assert res_6_3_dup["allowed"] is False and res_6_3_dup["status_code"] == "VETO_DUPLICATE_SYMBOL" and res_6_3_dup["max_lots"] == 0.0, f"6.3 Dup Fehler: {res_6_3_dup}"
    assert res_6_3_ndx["allowed"] is True and res_6_3_ndx["status_code"] == "GREEN_FULL", f"6.3 NDX Fehler: {res_6_3_ndx}"

    dwx_6_3_three = dict(
        dwx_6_1_fresh,
        open_positions=[
            {"symbol": "EURUSD", "direction": "LONG"},
            {"symbol": "XTIUSD", "direction": "LONG"},
            {"symbol": "NDX", "direction": "LONG"},
        ],
    )
    res_6_3_full = resono.evaluate_ftmo_risk(dwx_6_3_three, {"symbol": "GBPUSD=X", "direction": "LONG", "stop_distance_points": 0.0020})
    assert res_6_3_full["allowed"] is False and res_6_3_full["status_code"] == "VETO_OCCUPIED" and res_6_3_full["max_lots"] == 0.0, f"6.3 Full Fehler: {res_6_3_full}"
    print("  [OK] 6.3 Same-Symbol-Sperre (EURUSD.pro -> VETO_DUPLICATE_SYMBOL) & 3-Positions-Deckel (NDX frei, 4. Trade -> VETO_OCCUPIED)")

    # Szenario 6.4: Richtungsgebundener USD-Cluster-Deckel & Vorrang der Same-Symbol-Sperre
    dwx_6_4_anti = dict(
        dwx_6_1_fresh,
        open_positions=[
            {"symbol": "EURUSD", "direction": "LONG"},
            {"symbol": "XAUUSD", "direction": "LONG"},
        ],
    )
    res_6_4_gbp_l = resono.evaluate_ftmo_risk(dwx_6_4_anti, {"symbol": "GBPUSD=X", "direction": "LONG", "stop_distance_points": 0.0020})
    res_6_4_jpy_s = resono.evaluate_ftmo_risk(dwx_6_4_anti, {"symbol": "USDJPY=X", "direction": "SHORT", "stop_distance_points": 0.20, "point_value": 1000.0})
    assert res_6_4_gbp_l["allowed"] is False and res_6_4_gbp_l["status_code"] == "VETO_USD_CLUSTER" and res_6_4_gbp_l["max_lots"] == 0.0, f"6.4 GBP LONG Fehler: {res_6_4_gbp_l}"
    assert res_6_4_jpy_s["allowed"] is False and res_6_4_jpy_s["status_code"] == "VETO_USD_CLUSTER" and res_6_4_jpy_s["max_lots"] == 0.0, f"6.4 JPY SHORT Fehler: {res_6_4_jpy_s}"

    res_6_4_gbp_s = resono.evaluate_ftmo_risk(dwx_6_4_anti, {"symbol": "GBPUSD=X", "direction": "SHORT", "stop_distance_points": 0.0020, "point_value": 100000.0})
    res_6_4_xti_l = resono.evaluate_ftmo_risk(dwx_6_4_anti, {"symbol": "XTIUSD", "direction": "LONG", "stop_distance_points": 1.00, "point_value": 100.0})
    assert res_6_4_gbp_s["allowed"] is True and res_6_4_gbp_s["status_code"] == "GREEN_FULL", f"6.4 GBP SHORT Fehler: {res_6_4_gbp_s}"
    assert res_6_4_xti_l["allowed"] is True and res_6_4_xti_l["status_code"] == "GREEN_FULL", f"6.4 XTI LONG Fehler: {res_6_4_xti_l}"

    res_6_4_eur_s = resono.evaluate_ftmo_risk(dwx_6_4_anti, {"symbol": "EURUSD=X", "direction": "SHORT", "stop_distance_points": 0.0020, "point_value": 100000.0})
    assert res_6_4_eur_s["allowed"] is False and res_6_4_eur_s["status_code"] == "VETO_DUPLICATE_SYMBOL" and res_6_4_eur_s["max_lots"] == 0.0, f"6.4 EUR SHORT Fehler: {res_6_4_eur_s}"
    print("  [OK] 6.4 USD-Cluster-Deckel (ANTI_USD -> VETO_USD_CLUSTER | PRO_USD GBPUSD & XTIUSD frei | EURUSD SHORT -> VETO_DUPLICATE_SYMBOL)")

    # Szenario 6.5: Konto-Notbremse (-10 Prozent Gesamt-Drawdown) & Asset-Whitelist
    dwx_6_5_ko = dict(dwx_6_1_fresh, current_balance=90000.0, max_drawdown_pct=0.10)
    res_6_5_ko = resono.evaluate_ftmo_risk(dwx_6_5_ko, {"symbol": "EURUSD=X", "stop_distance_points": 0.0020})
    res_6_5_btc = resono.evaluate_ftmo_risk(dwx_6_1_fresh, {"symbol": "BTC-USD", "stop_distance_points": 500.0})
    assert res_6_5_ko["allowed"] is False and res_6_5_ko["zone"] == "RED" and res_6_5_ko["status_code"] == "MUTED_RED_ZONE" and res_6_5_ko["max_lots"] == 0.0, f"6.5 KO Fehler: {res_6_5_ko}"
    assert res_6_5_btc["allowed"] is False and res_6_5_btc["zone"] == "RED" and res_6_5_btc["status_code"] == "UNAUTHORIZED_PROP_ASSET" and res_6_5_btc["max_lots"] == 0.0, f"6.5 BTC Fehler: {res_6_5_btc}"
    print("  [OK] 6.5 Konto-Notbremse (-10% DD -> MUTED_RED_ZONE) & Whitelist (BTC-USD -> UNAUTHORIZED_PROP_ASSET)\n")

    print("============================================================")
    print("✅ ALLE 6 RESONO TEST-BATTERIEN ERFOLGREICH BESTANDEN (30/30)")
    print("============================================================")


if __name__ == "__main__":
    run_test_battery()
# --- ENDE DER DATEI ---