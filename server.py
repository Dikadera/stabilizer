#!/usr/bin/env python3
"""
Stabilizer Pro - Hands-Free Web UI Server & Engine Host
--------------------------------------------------------
Flask web application server hosting the commercial Web Dashboard for Stabilizer Auto-Swap.

Features:
- REST API for 1-click start, stop, status, balances, and configuration.
- Hands-Free background engine powered by Web3.py for 100% automated pop-up-free swapping.
- Server-Sent Events (SSE) live console log stream.
- Browser Wallet support integration.
- Auto-opens browser to http://localhost:5000 upon launch.
"""

import os
import sys
import time
import json
import queue
import random
import threading
import webbrowser
from decimal import Decimal
from typing import Dict, Any, List, Optional

from flask import Flask, render_template, request, jsonify, Response
from flask_cors import CORS
from dotenv import set_key, load_dotenv

# Import bot class and helpers from main.py
import main as bot_module
from main import StabilizerBot, load_config, Web3, ERC20_ABI

app = Flask(__name__, template_folder="templates", static_folder="static")
CORS(app)


# ── Global State & Threading ──────────────────────────────────────────────────
class BotManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.is_running = False
        self.stop_requested = False
        self.active_mode = "idle"  # 'idle', 'pingpong', 'loop', 'single'
        self.thread = None
        self.bot_instance: Optional[StabilizerBot] = None
        self.logs_queue = queue.Queue(maxsize=1000)
        self.recent_logs: List[Dict[str, Any]] = []

        # Stats
        self.stats = {
            "total_swaps": 0,
            "total_volume": 0.0,
            "eth_gas_spent": 0.0,
            "last_swap_time": None,
            "transactions": []
        }

    def add_log(self, text: str, log_type: str = "info"):
        timestamp = time.strftime("%H:%M:%S")
        entry = {"timestamp": timestamp, "text": text, "type": log_type}
        self.recent_logs.append(entry)
        if len(self.recent_logs) > 500:
            self.recent_logs.pop(0)
        
        try:
            self.logs_queue.put_nowait(entry)
        except queue.Full:
            pass

    def clear_logs(self):
        self.recent_logs.clear()

    def record_swap(self, from_tok: str, to_tok: str, amount: float, tx_hex: str, gas_eth: float = 0.0):
        with self.lock:
            self.stats["total_swaps"] += 1
            self.stats["total_volume"] += amount
            self.stats["eth_gas_spent"] += gas_eth
            self.stats["last_swap_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self.stats["transactions"].insert(0, {
                "timestamp": time.strftime("%H:%M:%S"),
                "from": from_tok,
                "to": to_tok,
                "amount": round(amount, 4),
                "tx_hex": tx_hex,
                "explorer_url": f"https://sepolia.etherscan.io/tx/{tx_hex}"
            })
            if len(self.stats["transactions"]) > 50:
                self.stats["transactions"].pop()

manager = BotManager()


# ── Custom Stdout Stream Redirection for Live UI Console ─────────────────────
class UILogStream:
    def __init__(self, original_stream):
        self.original_stream = original_stream

    def write(self, s):
        self.original_stream.write(s)
        clean = s.strip()
        if clean:
            log_type = "info"
            if "[OK]" in clean or "SWAP COMPLETE" in clean or "CONFIRMED" in clean:
                log_type = "success"
            elif "[!]" in clean or "WARNING" in clean or "reverted" in clean:
                log_type = "warning"
            elif "[ERROR]" in clean or "failed" in clean:
                log_type = "error"
            elif "[*]" in clean or "SWAP:" in clean or "PING-PONG" in clean:
                log_type = "accent"
            manager.add_log(clean, log_type)

    def flush(self):
        self.original_stream.flush()

sys.stdout = UILogStream(sys.stdout)


# ── Background Worker Function for Hands-Free Swapping ──────────────────────
def run_swapper_task(mode: str, params: Dict[str, Any]):
    manager.is_running = True
    manager.stop_requested = False
    manager.active_mode = mode

    try:
        config = load_config()
        bot = StabilizerBot(config)
        manager.bot_instance = bot

        print(f"[*] Initialized Hands-Free Engine for mode: {mode.upper()}")

        if mode == "pingpong":
            interval = int(params.get("interval", 30))
            supported_tokens = ["USDC", "USDT", "USDZ", "PYUSD"]
            print(f"[*] Starting Hands-Free Multi-Token Ping-Pong across {supported_tokens} (Interval: {interval}s)")

            count = 0
            last_from = None
            while not manager.stop_requested:
                count += 1
                
                # Check live balance for ALL supported tokens
                balances = {}
                for tok in supported_tokens:
                    try:
                        addr, _ = bot.resolve_token(tok)
                        dec = bot.decimals(addr)
                        bal = bot.balance(addr, dec)
                        balances[tok] = float(bal)
                    except Exception:
                        balances[tok] = 0.0

                # Find token with highest balance
                best_tok = max(balances, key=balances.get)
                best_bal = balances[best_tok]

                if best_bal <= 0.01:
                    print(f"[!] All token balances low (< 0.01). Waiting for testnet tokens... Sleeping {interval}s.")
                else:
                    # Determine target token to cycle through
                    if best_tok == "USDZ":
                        to_tok = "USDC" if last_from != "USDC" else "USDT"
                    elif best_tok == "USDC":
                        to_tok = "USDT"
                    elif best_tok == "USDT":
                        to_tok = "USDC"
                    else:  # PYUSD
                        to_tok = "USDZ"

                    if to_tok == best_tok:
                        to_tok = [t for t in supported_tokens if t != best_tok][0]

                    amount = round(best_bal * 0.999, 6)
                    print(f"\n[Hands-Free #{count}] Auto-rotating highest balance ({best_bal:,.4f} {best_tok}) --> {to_tok}")
                    success = bot.swap(amount, best_tok, to_tok)
                    if success:
                        manager.record_swap(best_tok, to_tok, amount, "confirmed")
                        last_from = best_tok

                for _ in range(interval):
                    if manager.stop_requested:
                        break
                    time.sleep(1)

        elif mode == "loop":
            interval = int(params.get("interval", 300))
            min_amt = float(params.get("min_amount", 1.0))
            max_amt = float(params.get("max_amount", 5.0))
            from_tok = params.get("from_token", "USDT")
            to_tok = params.get("to_token", "USDC")

            count = 0
            while not manager.stop_requested:
                count += 1
                amount = round(random.uniform(min_amt, max_amt), 4)
                print(f"\n[Loop #{count}] Swapping {amount} {from_tok} --> {to_tok}")
                success = bot.swap(amount, from_tok, to_tok)
                if success:
                    manager.record_swap(from_tok, to_tok, amount, "confirmed")

                for _ in range(interval):
                    if manager.stop_requested:
                        break
                    time.sleep(1)

        elif mode == "single":
            from_tok = params.get("from_token", "USDC")
            to_tok = params.get("to_token", "USDT")
            amount = float(params.get("amount", 1.0))

            print(f"[*] Executing Single Swap: {amount} {from_tok} --> {to_tok}")
            success = bot.swap(amount, from_tok, to_tok)
            if success:
                manager.record_swap(from_tok, to_tok, amount, "confirmed")

    except Exception as e:
        print(f"[ERROR] Engine exception: {e}")
    finally:
        manager.is_running = False
        manager.stop_requested = False
        manager.active_mode = "idle"
        print("[*] Hands-Free Engine stopped.")


# ── Web Routes & API Endpoints ───────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("index.html")


def get_web3_instance(primary_rpc: str) -> Optional[Web3]:
    """Tries primary RPC and fallbacks to ensure connection stability."""
    rpcs = [
        primary_rpc,
        "https://rpc.sepolia.org",
        "https://1rpc.io/sepolia",
        "https://ethereum-sepolia-rpc.publicnode.com",
        "https://ethereum-sepolia.blockpi.network/v1/rpc/public"
    ]
    for rpc in rpcs:
        if not rpc:
            continue
        try:
            w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 6}))
            if w3.is_connected():
                return w3
        except Exception:
            continue
    return None


@app.route("/api/status", methods=["GET"])
def get_status():
    config = load_config()
    wallet_addr = ""
    chain_id = 11155111
    
    if config.get("PRIVATE_KEY") and config.get("RPC_URL"):
        try:
            w3 = get_web3_instance(config["RPC_URL"])
            if w3:
                account = w3.eth.account.from_key(config["PRIVATE_KEY"])
                wallet_addr = account.address
                chain_id = w3.eth.chain_id
        except Exception:
            pass

    return jsonify({
        "running": manager.is_running,
        "active_mode": manager.active_mode,
        "wallet_address": wallet_addr,
        "chain_id": chain_id,
        "rpc_url": config.get("RPC_URL", ""),
        "router_address": config.get("ROUTER_ADDRESS", ""),
        "stats": manager.stats
    })


@app.route("/api/balances", methods=["GET"])
def get_balances():
    config = load_config()
    balances = {"USDT": 0.0, "USDC": 0.0, "USDZ": 0.0, "PYUSD": 0.0, "ETH": 0.0}

    if not config.get("PRIVATE_KEY") or not config.get("RPC_URL"):
        return jsonify({"balances": balances, "error": "Missing key or RPC in .env"})

    try:
        w3 = get_web3_instance(config["RPC_URL"])
        if w3:
            account = w3.eth.account.from_key(config["PRIVATE_KEY"])
            wallet = account.address
            
            # ETH balance
            eth_wei = w3.eth.get_balance(wallet)
            balances["ETH"] = round(float(Decimal(eth_wei) / Decimal(10**18)), 4)

            # Token balances
            tokens = {
                "USDT": config.get("USDT_ADDRESS", "0xee0418Bd560613fbcF924C36235AB1ec301D4933"),
                "USDC": config.get("USDC_ADDRESS", "0x77ef087024F87976aAdA0Aa7F73BB8EAe6E9dda1"),
                "USDZ": config.get("USDZ_ADDRESS", "0x55Cc481D28Db3f1ffc9347745AA6fbB940505BdD"),
                "PYUSD": config.get("PYUSD_ADDRESS", "0xF11Cf5a42c0a4F7e5BADe92c634Fd2649F4Ef53e")
            }

            for sym, addr in tokens.items():
                if addr and Web3.is_address(addr):
                    try:
                        contract = w3.eth.contract(address=Web3.to_checksum_address(addr), abi=ERC20_ABI)
                        dec = contract.functions.decimals().call()
                        raw_bal = contract.functions.balanceOf(wallet).call()
                        balances[sym] = round(float(Decimal(raw_bal) / Decimal(10**dec)), 4)
                    except Exception:
                        pass
    except Exception as e:
        return jsonify({"balances": balances, "error": str(e)})

    return jsonify({"balances": balances})


@app.route("/api/config", methods=["GET", "POST"])
def handle_config():
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    if request.method == "GET":
        cfg = load_config()
        pk = cfg.get("PRIVATE_KEY", "")
        masked_pk = pk[:4] + "..." + pk[-4:] if len(pk) > 10 else pk
        return jsonify({
            "PRIVATE_KEY": masked_pk,
            "RPC_URL": cfg.get("RPC_URL", ""),
            "ROUTER_ADDRESS": cfg.get("ROUTER_ADDRESS", ""),
            "USDT_ADDRESS": cfg.get("USDT_ADDRESS", ""),
            "USDC_ADDRESS": cfg.get("USDC_ADDRESS", ""),
            "USDZ_ADDRESS": cfg.get("USDZ_ADDRESS", ""),
            "PYUSD_ADDRESS": cfg.get("PYUSD_ADDRESS", "")
        })

    data = request.json or {}
    for key, val in data.items():
        if val and not str(val).startswith("..."):
            set_key(env_path, key, str(val).strip())
    
    load_dotenv(override=True)
    return jsonify({"status": "success", "message": ".env configuration updated successfully!"})


@app.route("/api/start", methods=["POST"])
def start_bot():
    if manager.is_running:
        return jsonify({"status": "error", "message": "Bot is already running!"}), 400

    data = request.json or {}
    mode = data.get("mode", "pingpong")

    manager.thread = threading.Thread(target=run_swapper_task, args=(mode, data), daemon=True)
    manager.thread.start()

    return jsonify({"status": "success", "message": f"Hands-Free Bot started in {mode.upper()} mode!"})


@app.route("/api/stop", methods=["POST"])
def stop_bot():
    if not manager.is_running:
        return jsonify({"status": "error", "message": "Bot is not running!"}), 400

    manager.stop_requested = True
    manager.is_running = False
    manager.active_mode = "idle"
    print("[*] Stop requested by user from Web Dashboard...")
    return jsonify({"status": "success", "message": "Hands-Free Bot engine stopped."})


@app.route("/api/logs", methods=["GET"])
def get_logs():
    return jsonify({"logs": manager.recent_logs})


@app.route("/api/stream-logs")
def stream_logs():
    def event_stream():
        for entry in manager.recent_logs[-50:]:
            yield f"data: {json.dumps(entry)}\n\n"

        while True:
            try:
                entry = manager.logs_queue.get(timeout=20)
                yield f"data: {json.dumps(entry)}\n\n"
            except queue.Empty:
                yield "data: {\"keepalive\": true}\n\n"

    return Response(event_stream(), mimetype="text/event-stream")


def start_server(port: int = 5000, open_browser: bool = True):
    print(f"\n{'=' * 60}")
    print(f"  STABILIZER PRO HANDS-FREE AUTO-SWAP DASHBOARD")
    print(f"  URL: http://localhost:{port}")
    print(f"  Execution: 100% Automated (Zero Wallet Popups)")
    print(f"{'=' * 60}\n")

    if open_browser:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{port}")).start()

    app.run(host="0.0.0.0", port=port, debug=False)


if __name__ == "__main__":
    start_server(port=5000, open_browser=True)
