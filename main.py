#!/usr/bin/env python3
"""
Stabilizer Finance Testnet Auto-Swap Bot
-----------------------------------------
Farms volume/points on Stabilizer Finance testnet by automatically swapping
ERC20 tokens via the Stabilizer router contract.

Features:
- Web3.py RPC integration
- .env key loading
- ERC20 auto-approval check (infinite approve)
- Full logging (tx hash, balances before/after, gas used, explorer URL)
- CLI loop mode with randomized amounts and configurable intervals
- 3-attempt retry error handling
"""

import os
import sys
import time
import json
import random
import argparse
import getpass
from typing import Dict, Tuple, Optional
from decimal import Decimal

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from dotenv import load_dotenv

try:
    import requests
except ImportError:
    requests = None

try:
    from web3 import Web3
    from web3.exceptions import TransactionNotFound, TimeExhausted
except ImportError:
    print("[ERROR] web3.py is not installed. Run: pip install web3 python-dotenv")
    sys.exit(1)

try:
    import colorama
    from colorama import Fore, Style
    colorama.init(autoreset=True)
    GREEN = Fore.GREEN
    RED   = Fore.RED
    YELLOW = Fore.YELLOW
    CYAN  = Fore.CYAN
    RESET = Style.RESET_ALL
except ImportError:
    GREEN = RED = YELLOW = CYAN = RESET = ""

# ── Standard ERC20 ABI ────────────────────────────────────────────────────────
ERC20_ABI = [
    {"constant": True,  "inputs": [{"name": "_owner",   "type": "address"}],
     "name": "balanceOf", "outputs": [{"name": "balance", "type": "uint256"}], "type": "function"},
    {"constant": True,  "inputs": [{"name": "_owner",   "type": "address"},
                                    {"name": "_spender", "type": "address"}],
     "name": "allowance", "outputs": [{"name": "remaining", "type": "uint256"}], "type": "function"},
    {"constant": False, "inputs": [{"name": "_spender", "type": "address"},
                                    {"name": "_value",   "type": "uint256"}],
     "name": "approve",   "outputs": [{"name": "success", "type": "bool"}], "type": "function"},
    {"constant": True,  "inputs": [], "name": "decimals",
     "outputs": [{"name": "", "type": "uint8"}],   "type": "function"},
    {"constant": True,  "inputs": [], "name": "symbol",
     "outputs": [{"name": "", "type": "string"}],  "type": "function"},
]

# ── Stabilizer Router ABI ────────────────────────────────────────────────────
# Selector: fe029156 = swap(address,address,uint256,uint256)
# Confirmed from on-chain tx decoding — no `to` param, recipient = msg.sender
ROUTER_ABI = [
    {
        "inputs": [
            {"internalType": "address", "name": "tokenIn",      "type": "address"},
            {"internalType": "address", "name": "tokenOut",     "type": "address"},
            {"internalType": "uint256", "name": "amountIn",     "type": "uint256"},
            {"internalType": "uint256", "name": "minAmountOut", "type": "uint256"}
        ],
        "name": "swap",
        "outputs": [{"internalType": "uint256", "name": "amountOut", "type": "uint256"}],
        "stateMutability": "nonpayable",
        "type": "function"
    }
]

MAX_UINT256 = 2 ** 256 - 1


# ── Config ───────────────────────────────────────────────────────────────────
def load_config() -> Dict[str, str]:
    load_dotenv()

    rpc_url = os.getenv("RPC_URL", "").strip()
    if not rpc_url:
        rpc_url = input("Enter Sepolia RPC URL: ").strip()
        if not rpc_url:
            print(f"{RED}[ERROR] RPC URL required.{RESET}"); sys.exit(1)

    private_key = os.getenv("PRIVATE_KEY", "").strip()
    if not private_key:
        private_key = getpass.getpass("Enter Private Key (hidden): ").strip()
        if not private_key:
            print(f"{RED}[ERROR] Private key required.{RESET}"); sys.exit(1)
    if private_key.startswith("0x"):
        private_key = private_key[2:]

    router = os.getenv("ROUTER_ADDRESS", "").strip()
    if not router or not Web3.is_address(router):
        print(f"{RED}[ERROR] ROUTER_ADDRESS missing or invalid in .env{RESET}"); sys.exit(1)

    return {
        "RPC_URL":       rpc_url,
        "PRIVATE_KEY":   private_key,
        "ROUTER_ADDRESS": router,
        "USDT_ADDRESS":  os.getenv("USDT_ADDRESS",  "").strip(),
        "USDC_ADDRESS":  os.getenv("USDC_ADDRESS",  "").strip(),
        "USDZ_ADDRESS":  os.getenv("USDZ_ADDRESS",  "").strip(),
        "PYUSD_ADDRESS": os.getenv("PYUSD_ADDRESS", "").strip(),
        "USDS_ADDRESS":  os.getenv("USDS_ADDRESS",  "").strip(),
        "EXPLORER_URL":  os.getenv("EXPLORER_URL",  "https://sepolia.etherscan.io").rstrip("/"),
    }


# ── Main Swapper Class ────────────────────────────────────────────────────────
class StabilizerBot:

    def __init__(self, config: Dict[str, str]):
        self.config = config
        primary_rpc = config["RPC_URL"]
        fallback_rpcs = [
            primary_rpc,
            "https://rpc.sepolia.org",
            "https://1rpc.io/sepolia",
            "https://ethereum-sepolia-rpc.publicnode.com",
            "https://ethereum-sepolia.blockpi.network/v1/rpc/public"
        ]

        # Deduplicate while preserving order
        unique_rpcs = []
        for rpc in fallback_rpcs:
            if rpc and rpc not in unique_rpcs:
                unique_rpcs.append(rpc)

        connected = False
        for rpc in unique_rpcs:
            try:
                w3_test = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 10}))
                if w3_test.is_connected():
                    self.w3 = w3_test
                    self.config["RPC_URL"] = rpc
                    connected = True
                    break
            except Exception:
                continue

        if not connected:
            print(f"{RED}[ERROR] Cannot connect to any Sepolia RPC URL (tried {len(unique_rpcs)} RPCs){RESET}")
            sys.exit(1)

        self.account        = self.w3.eth.account.from_key(config["PRIVATE_KEY"])
        self.wallet         = self.account.address
        self.chain_id       = self.w3.eth.chain_id
        self.router_address = Web3.to_checksum_address(config["ROUTER_ADDRESS"])
        self.router         = self.w3.eth.contract(address=self.router_address, abi=ROUTER_ABI)

        print(f"{GREEN}[OK] Chain ID : {self.chain_id}{RESET}")
        print(f"{GREEN}[OK] Wallet   : {self.wallet}{RESET}")
        print(f"{GREEN}[OK] Router   : {self.router_address}{RESET}")

    # ── Helpers ───────────────────────────────────────────────────────────────

    def resolve_token(self, sym_or_addr: str) -> Tuple[str, str]:
        upper = sym_or_addr.strip().upper()
        known_defaults = {
            "USDT": "0xee0418Bd560613fbcF924C36235AB1ec301D4933",
            "USDC": "0x77ef087024F87976aAdA0Aa7F73BB8EAe6E9dda1",
            "USDZ": "0x55Cc481D28Db3f1ffc9347745AA6fbB940505BdD",
            "PYUSD": "0xF11Cf5a42c0a4F7e5BADe92c634Fd2649F4Ef53e"
        }
        if upper in known_defaults:
            addr = self.config.get(f"{upper}_ADDRESS", "").strip()
            if not addr or not Web3.is_address(addr):
                addr = known_defaults[upper]
            return Web3.to_checksum_address(addr), upper
        if Web3.is_address(sym_or_addr):
            addr = Web3.to_checksum_address(sym_or_addr)
            try:
                sym = self.w3.eth.contract(address=addr, abi=ERC20_ABI).functions.symbol().call()
            except Exception:
                sym = addr[:8] + "..."
            return addr, sym
        raise ValueError(f"Unknown token: {sym_or_addr}")

    def decimals(self, token_addr: str) -> int:
        try:
            return self.w3.eth.contract(address=token_addr, abi=ERC20_ABI).functions.decimals().call()
        except Exception:
            return 6

    def balance(self, token_addr: str, dec: int) -> Decimal:
        raw = self.w3.eth.contract(address=token_addr, abi=ERC20_ABI).functions.balanceOf(self.wallet).call()
        return Decimal(raw) / Decimal(10 ** dec)

    def approve(self, token_addr: str, amount_wei: int) -> bool:
        contract  = self.w3.eth.contract(address=token_addr, abi=ERC20_ABI)
        allowance = contract.functions.allowance(self.wallet, self.router_address).call()
        if allowance >= amount_wei:
            print(f"{GREEN}[OK] Allowance already sufficient.{RESET}")
            return True

        print(f"{YELLOW}[*] Approving router for token {token_addr[:10]}...{RESET}")
        try:
            nonce  = self.w3.eth.get_transaction_count(self.wallet)
            tx     = contract.functions.approve(self.router_address, MAX_UINT256).build_transaction({
                "from": self.wallet, "nonce": nonce,
                "gasPrice": self.w3.eth.gas_price, "chainId": self.chain_id
            })
            signed = self.w3.eth.account.sign_transaction(tx, self.config["PRIVATE_KEY"])
            raw    = getattr(signed, "raw_transaction", getattr(signed, "rawTransaction", None))
            h      = self.w3.eth.send_raw_transaction(raw)
            print(f"{CYAN}[*] Approval TX: {h.hex()}{RESET}")
            rcpt   = self.w3.eth.wait_for_transaction_receipt(h, timeout=120)
            if rcpt.status == 1:
                print(f"{GREEN}[OK] Approved. Gas used: {rcpt.gasUsed:,}{RESET}")
                return True
            print(f"{RED}[ERROR] Approval reverted.{RESET}")
            return False
        except Exception as e:
            print(f"{RED}[ERROR] Approval failed: {e}{RESET}")
            return False

    def ping_app_ui(self, tx_hex: str):
        """Send HTTP ping signal to app.stabilizer.finance to trigger UI/indexer updates."""
        if requests is None:
            return
        try:
            url = f"https://app.stabilizer.finance/swap?tx={tx_hex}&address={self.wallet}"
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            res = requests.get(url, headers=headers, timeout=5)
            print(f"{CYAN}[*] App UI ping sent to app.stabilizer.finance (HTTP {res.status_code}){RESET}")
        except Exception:
            pass

    # ── Core Swap ─────────────────────────────────────────────────────────────

    def _single_swap(self, from_addr: str, to_addr: str, amount_wei: int, label: str) -> Optional[Tuple[bool, int]]:
        """Execute one on-chain swap(tokenIn, tokenOut, amountIn, minAmountOut). Returns (success, out_amount_wei)."""
        for attempt in range(1, 4):
            print(f"{CYAN}[*] {label} — Attempt {attempt}/3 ...{RESET}")
            try:
                nonce = self.w3.eth.get_transaction_count(self.wallet)
                fn = self.router.functions.swap(
                    from_addr,
                    to_addr,
                    amount_wei,
                    0           # minAmountOut — no slippage on testnet
                )
                try:
                    gas = int(fn.estimate_gas({"from": self.wallet}) * 1.3)
                except Exception:
                    gas = 300_000

                tx_data = fn.build_transaction({
                    "from": self.wallet, "nonce": nonce,
                    "gas": gas, "gasPrice": self.w3.eth.gas_price,
                    "chainId": self.chain_id
                })
                signed = self.w3.eth.account.sign_transaction(tx_data, self.config["PRIVATE_KEY"])
                raw    = getattr(signed, "raw_transaction", getattr(signed, "rawTransaction", None))
                h      = self.w3.eth.send_raw_transaction(raw)
                tx_hex = h.hex()
                print(f"{GREEN}[OK] TX Sent  : {tx_hex}{RESET}")
                print(f"{CYAN}[*] Explorer  : {self.config['EXPLORER_URL']}/tx/{tx_hex}{RESET}")
                rcpt = self.w3.eth.wait_for_transaction_receipt(h, timeout=180)
                if rcpt.status == 1:
                    eff_gp = getattr(rcpt, "effectiveGasPrice", self.w3.eth.gas_price)
                    fee    = (rcpt.gasUsed * eff_gp) / 10 ** 18
                    print(f"{GREEN}[OK] {label} confirmed | Block {rcpt.blockNumber} | Gas {rcpt.gasUsed:,} | Fee {fee:.6f} ETH{RESET}")
                    self.ping_app_ui(tx_hex)
                    return True, rcpt
                else:
                    print(f"{RED}[!] {label} reverted on attempt {attempt}.{RESET}")
            except (TimeExhausted, TransactionNotFound) as e:
                print(f"{YELLOW}[!] Timeout on attempt {attempt}: {e}{RESET}")
            except Exception as e:
                print(f"{RED}[!] Error on attempt {attempt}: {e}{RESET}")
            time.sleep(4)
        return False, None

    def swap(self, amount: float, from_token: str, to_token: str) -> bool:
        from_addr, from_sym = self.resolve_token(from_token)
        to_addr,   to_sym   = self.resolve_token(to_token)
        usdz_addr, _        = self.resolve_token("USDZ")

        from_dec = self.decimals(from_addr)
        to_dec   = self.decimals(to_addr)
        uz_dec   = self.decimals(usdz_addr)

        amount_wei = int(Decimal(str(amount)) * Decimal(10 ** from_dec))

        from_bal_before = self.balance(from_addr, from_dec)
        to_bal_before   = self.balance(to_addr,   to_dec)

        print(f"\n{CYAN}{'=' * 54}")
        print(f"  SWAP: {amount} {from_sym} --> {to_sym}")
        print(f"{'=' * 54}{RESET}")
        print(f"[*] Before: {from_bal_before:.6f} {from_sym} | {to_bal_before:.6f} {to_sym}")

        if from_bal_before < Decimal(str(amount)):
            print(f"{RED}[ERROR] Insufficient {from_sym}. Have: {from_bal_before:.6f}, Need: {amount}{RESET}")
            return False

        is_from_usdz = from_addr.lower() == usdz_addr.lower()
        is_to_usdz   = to_addr.lower()   == usdz_addr.lower()
        direct_pair  = is_from_usdz or is_to_usdz

        if not direct_pair:
            # Two-hop: collateral -> USDZ -> collateral (auto-routed internally)
            print(f"{CYAN}[*] Routing: {from_sym} --> USDZ --> {to_sym} (2-hop via router){RESET}")

            if not self.approve(from_addr, amount_wei):
                return False

            # Hop 1: from_token → USDZ
            uz_before = self.balance(usdz_addr, uz_dec)
            ok, _     = self._single_swap(from_addr, usdz_addr, amount_wei, f"{from_sym}->USDZ")
            if not ok:
                print(f"{RED}[ERROR] Hop 1 ({from_sym}->USDZ) failed.{RESET}")
                return False

            time.sleep(2)
            uz_after    = self.balance(usdz_addr, uz_dec)
            usdz_gained = uz_after - uz_before
            print(f"[*] USDZ gained from hop 1: {usdz_gained:.6f}")

            if usdz_gained <= 0:
                print(f"{RED}[ERROR] No USDZ received in hop 1.{RESET}")
                return False

            usdz_wei = int(usdz_gained * Decimal(10 ** uz_dec))
            if not self.approve(usdz_addr, usdz_wei):
                return False

            # Hop 2: USDZ → to_token
            ok, _ = self._single_swap(usdz_addr, to_addr, usdz_wei, f"USDZ->{to_sym}")
            success = ok
        else:
            # Direct single hop (one of them is USDZ)
            if not self.approve(from_addr, amount_wei):
                return False
            ok, _   = self._single_swap(from_addr, to_addr, amount_wei, f"{from_sym}->{to_sym}")
            success = ok

        if success:
            time.sleep(2)
            from_bal_after = self.balance(from_addr, from_dec)
            to_bal_after   = self.balance(to_addr,   to_dec)
            print(f"\n{GREEN}{'=' * 54}")
            print(f"  SWAP COMPLETE")
            print(f"{'=' * 54}")
            print(f"  {from_sym:<6}: {from_bal_before:.6f} --> {from_bal_after:.6f}  ({from_bal_after - from_bal_before:+.6f})")
            print(f"  {to_sym:<6}: {to_bal_before:.6f} --> {to_bal_after:.6f}  ({to_bal_after - to_bal_before:+.6f})")
            print(f"{'=' * 54}{RESET}\n")
        else:
            print(f"{RED}[ERROR] Swap failed after all attempts.{RESET}")
        return success


# ── CLI ───────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Stabilizer Finance Testnet Auto-Swap Bot")
    parser.add_argument("--web", "--ui", action="store_true",  help="Launch commercial Web Dashboard UI (http://localhost:5000)")
    parser.add_argument("--loop",       action="store_true",  help="Run one direction continuously")
    parser.add_argument("--pingpong",   action="store_true",  help="Alternate USDC<->USDT using full balance each leg")
    parser.add_argument("--interval",   type=int,   default=30,   help="Seconds between each swap leg (default: 30)")
    parser.add_argument("--min-amount", type=float, default=1.0,  help="Min swap amount for --loop mode (default: 1.0)")
    parser.add_argument("--max-amount", type=float, default=5.0,  help="Max swap amount for --loop mode (default: 5.0)")
    parser.add_argument("--from-token", type=str,   default="USDT", help="Source token for single/loop mode (default: USDT)")
    parser.add_argument("--to-token",   type=str,   default="USDC", help="Dest token for single/loop mode (default: USDC)")
    parser.add_argument("--rpc-url",    type=str,   help="Override RPC URL from .env")
    args = parser.parse_args()

    if args.web:
        import server
        server.start_server(port=5000, open_browser=True)
        return

    config = load_config()
    if args.rpc_url:
        config["RPC_URL"] = args.rpc_url

    bot = StabilizerBot(config)

    # ── Ping-Pong Mode ──────────────────────────────────────────────────
    if args.pingpong:
        supported_tokens = ["USDC", "USDT", "USDZ", "PYUSD"]
        print(f"\n{GREEN}[=== MULTI-TOKEN DYNAMIC PING-PONG MODE ===]{RESET}")
        print(f"[*] Tokens   : {', '.join(supported_tokens)}")
        print(f"[*] Strategy : Automatically finds & swaps full balance (99.9%) of largest holding token")
        print(f"[*] Interval : {args.interval}s between each leg")
        print("Press Ctrl+C to stop.\n")

        count = 0
        last_from = None
        try:
            while True:
                count += 1
                balances = {}
                for tok in supported_tokens:
                    try:
                        addr, _ = bot.resolve_token(tok)
                        dec = bot.decimals(addr)
                        bal = bot.balance(addr, dec)
                        balances[tok] = float(bal)
                    except Exception:
                        balances[tok] = 0.0

                best_tok = max(balances, key=balances.get)
                best_bal = balances[best_tok]

                if best_bal <= 0.01:
                    print(f"{YELLOW}[!] All token balances low (< 0.01). Waiting for funds... Sleeping {args.interval}s.{RESET}")
                else:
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
                    print(f"\n{CYAN}[Ping-Pong #{count}] Auto-rotating highest balance ({best_bal:,.4f} {best_tok}) --> {to_tok}{RESET}")
                    success = bot.swap(amount, best_tok, to_tok)
                    if success:
                        last_from = best_tok

                print(f"{CYAN}[*] Sleeping {args.interval}s ...{RESET}\n")
                time.sleep(args.interval)

        except KeyboardInterrupt:
            print(f"\n{YELLOW}[!] Ping-pong stopped. Total legs executed: {count}{RESET}")

    # ── Loop Mode ────────────────────────────────────────────────────
    elif args.loop:
        print(f"\n{GREEN}[=== LOOP MODE ===]{RESET}")
        print(f"[*] Interval  : {args.interval}s (~{args.interval / 60:.1f} min)")
        print(f"[*] Range     : {args.min_amount} - {args.max_amount} {args.from_token}")
        print(f"[*] Direction : {args.from_token} --> {args.to_token}")
        print("Press Ctrl+C to stop.\n")

        count = 0
        try:
            while True:
                count += 1
                amount = round(random.uniform(args.min_amount, args.max_amount), 4)
                print(f"\n{CYAN}[Loop #{count}] Swapping {amount} {args.from_token} --> {args.to_token}{RESET}")
                bot.swap(amount, args.from_token, args.to_token)
                print(f"{CYAN}[*] Sleeping {args.interval}s ...{RESET}")
                time.sleep(args.interval)
        except KeyboardInterrupt:
            print(f"\n{YELLOW}[!] Stopped. Total swaps executed: {count}{RESET}")

    # ── Single Swap ────────────────────────────────────────────────
    else:
        amount = round(random.uniform(args.min_amount, args.max_amount), 4)
        print(f"[*] Single swap: {amount} {args.from_token} --> {args.to_token}")
        bot.swap(amount, args.from_token, args.to_token)


if __name__ == "__main__":
    main()
