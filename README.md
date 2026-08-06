# Stabilizer Pro - Non-Custodial Auto-Swap Terminal 🤖📈

A commercial Web3 auto-swap & volume farming application for **Stabilizer Finance** (`https://app.stabilizer.finance/swap`) featuring **Browser Web3 Wallet Connect** (MetaMask, Rabby, OKX, Coinbase Wallet, etc.).

---

## 🌟 Key Features & Commercial Highlights

- **🔒 100% Non-Custodial**: Zero private key storage or inputs! Customers sign approvals and swaps directly in their browser wallet extension.
- **🌐 Universal Wallet Connect**: Supports **MetaMask**, **Rabby Wallet**, **OKX Wallet**, **Coinbase Wallet**, **Trust Wallet**, and all EIP-1193 browser providers.
- **⚡ 1-Click Network Switcher**: Automatically prompts the connected wallet to switch to Sepolia Testnet (Chain ID 11155111 / `0xaa36a7`).
- **🔄 Multi-Token Dynamic Auto-Rotation Ping-Pong**: Automatically detects the token holding your largest balance (`USDZ`, `USDC`, `USDT`, `PYUSD`) and rotates 99.9% of funds continuously across all 4 tokens.
- **📊 Real-time On-Chain Stats**: Live metrics tracking Total Swaps, Total Volume ($), Gas Fees (ETH), and live wallet balances.
- **📟 Embedded Live Log Console**: Ethers.js transaction logs with block confirmation numbers, gas fee breakdowns, and direct Sepolia Etherscan links.

---

## 🛠️ Step 1: Installation & Setup

1. **Clone / Open Project Directory**:
   ```bash
   cd stabilizer-auto-swap
   ```

2. **Install Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## 🌐 Launching the Web3 UI Dashboard

Run the following command to start the Web UI host:

```bash
python main.py --web
```
*or*
```bash
python server.py
```

This will automatically launch the web server and open **`http://localhost:5000`** in your browser!

---

## 🦊 How Customers Use the Web Dashboard

1. Open **`http://localhost:5000`** in your browser.
2. Click **`Connect Wallet`** in the top navigation bar.
3. Your browser wallet (MetaMask / Rabby / OKX) will pop up — approve the connection.
4. Select your mode:
   - **Ping-Pong (Max)**: Automatically finds your largest token balance (e.g. 623,289 USDZ) and auto-rotates it across all tokens.
   - **Random Loop**: Continuous volume generation within min/max bounds.
   - **Single Swap**: One-off manual swap test.
5. Click **`START AUTO-SWAP ENGINE`**!
6. Confirm approval / swap in your wallet popup.

---

*Disclaimer: This software is intended for testnet volume testing and points farming purposes only.*
