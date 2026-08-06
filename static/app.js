/* ==========================================================================
   Stabilizer Pro - Auto-Swap & Points Farming Controller
   ========================================================================== */

document.addEventListener("DOMContentLoaded", () => {
  // ── State Variables ──────────────────────────────────────────────────────
  let signingMode = "handsfree"; // 'handsfree' (zero popups) vs 'browser' (MetaMask/Rabby)
  let currentMode = "pingpong";
  let isRunning = false;
  let eventSource = null;

  // Browser Wallet State (for 'browser' mode)
  let provider = null;
  let signer = null;
  let userAccount = null;

  // ── DOM Elements ─────────────────────────────────────────────────────────
  const walletAddressEl = document.getElementById("walletAddress");
  const engineStatusBadge = document.getElementById("engineStatusBadge");
  const engineStatusText = document.getElementById("engineStatusText");

  const statSwaps = document.getElementById("statSwaps");
  const statVolume = document.getElementById("statVolume");
  const statGas = document.getElementById("statGas");
  const statRouter = document.getElementById("statRouter");

  const balUSDC = document.getElementById("balUSDC");
  const balUSDT = document.getElementById("balUSDT");
  const balUSDZ = document.getElementById("balUSDZ");
  const balPYUSD = document.getElementById("balPYUSD");
  const balETH = document.getElementById("balETH");
  const btnRefreshBalances = document.getElementById("btnRefreshBalances");

  const btnModeHandsFree = document.getElementById("btnModeHandsFree");
  const btnModeBrowserWallet = document.getElementById("btnModeBrowserWallet");
  const engineHelpText = document.getElementById("engineHelpText");

  const modeTabs = document.querySelectorAll(".mode-tab");
  const groupInterval = document.getElementById("groupInterval");
  const groupTokens = document.getElementById("groupTokens");
  const groupAmounts = document.getElementById("groupAmounts");
  const groupMinAmt = document.getElementById("groupMinAmt");
  const groupMaxAmt = document.getElementById("groupMaxAmt");

  const inputInterval = document.getElementById("inputInterval");
  const selectFromToken = document.getElementById("selectFromToken");
  const selectToToken = document.getElementById("selectToToken");
  const inputMinAmount = document.getElementById("inputMinAmount");
  const inputMaxAmount = document.getElementById("inputMaxAmount");

  const btnStartBot = document.getElementById("btnStartBot");
  const btnStopBot = document.getElementById("btnStopBot");

  const toggleConfigHeader = document.getElementById("toggleConfigHeader");
  const configBody = document.getElementById("configBody");
  const inputPrivateKey = document.getElementById("inputPrivateKey");
  const inputRpcUrl = document.getElementById("inputRpcUrl");
  const btnSaveConfig = document.getElementById("btnSaveConfig");

  const terminalBox = document.getElementById("terminalBox");
  const chkAutoScroll = document.getElementById("chkAutoScroll");
  const btnClearLogs = document.getElementById("btnClearLogs");
  const txTableBody = document.getElementById("txTableBody");

  // ── Engine Type Toggle (Hands-Free vs Browser Wallet) ────────────────────
  btnModeHandsFree.addEventListener("click", () => {
    signingMode = "handsfree";
    btnModeHandsFree.classList.add("active");
    btnModeBrowserWallet.classList.remove("active");
    engineHelpText.textContent = "✨ Hands-Free Engine runs 100% automatically in background with ZERO wallet popups.";
    fetchStatus();
    fetchBalances();
  });

  btnModeBrowserWallet.addEventListener("click", async () => {
    signingMode = "browser";
    btnModeBrowserWallet.classList.add("active");
    btnModeHandsFree.classList.remove("active");
    engineHelpText.textContent = "🦊 Browser Mode connects MetaMask/Rabby for wallet modal signing.";
    
    if (window.ethereum) {
      try {
        provider = new ethers.BrowserProvider(window.ethereum);
        const accounts = await provider.send("eth_requestAccounts", []);
        if (accounts && accounts.length > 0) {
          signer = await provider.getSigner();
          userAccount = accounts[0];
          const formatted = `${userAccount.substring(0, 6)}...${userAccount.substring(userAccount.length - 4)}`;
          walletAddressEl.textContent = formatted;
          addLog(`[OK] Connected browser wallet: ${userAccount}`, "success");
        }
      } catch (e) {
        addLog(`[!] Wallet connect error: ${e.message}`, "warning");
      }
    }
  });

  // ── Mode Switch Handler ──────────────────────────────────────────────────
  modeTabs.forEach(tab => {
    tab.addEventListener("click", () => {
      modeTabs.forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      currentMode = tab.dataset.mode;
      updateFormVisibility();
    });
  });

  function updateFormVisibility() {
    if (currentMode === "pingpong") {
      groupInterval.classList.remove("hidden");
      groupTokens.classList.add("hidden");
      groupAmounts.classList.add("hidden");
    } else if (currentMode === "loop") {
      groupInterval.classList.remove("hidden");
      groupTokens.classList.remove("hidden");
      groupAmounts.classList.remove("hidden");
      groupMinAmt.classList.remove("hidden");
      groupMaxAmt.classList.remove("hidden");
    } else if (currentMode === "single") {
      groupInterval.classList.add("hidden");
      groupTokens.classList.remove("hidden");
      groupAmounts.classList.remove("hidden");
      groupMinAmt.classList.remove("hidden");
      groupMaxAmt.classList.add("hidden");
    }
  }

  // ── API Fetchers ─────────────────────────────────────────────────────────
  async function fetchStatus() {
    try {
      const res = await fetch("/api/status");
      const data = await res.json();

      if (data.wallet_address) {
        const addr = data.wallet_address;
        walletAddressEl.textContent = `${addr.substring(0, 6)}...${addr.substring(addr.length - 4)}`;
      } else {
        walletAddressEl.textContent = "0x...";
      }

      if (data.router_address) {
        const r = data.router_address;
        statRouter.textContent = `${r.substring(0, 7)}...${r.substring(r.length - 5)}`;
      }

      // Update Running Status
      isRunning = data.running;
      if (isRunning) {
        engineStatusBadge.className = "status-badge engine-status running";
        engineStatusText.textContent = `RUNNING (${data.active_mode.toUpperCase()})`;
        btnStartBot.classList.add("hidden");
        btnStopBot.classList.remove("hidden");
      } else {
        engineStatusBadge.className = "status-badge engine-status idle";
        engineStatusText.textContent = "IDLE";
        btnStartBot.classList.remove("hidden");
        btnStopBot.classList.add("hidden");
      }

      // Update Stats
      if (data.stats) {
        statSwaps.textContent = data.stats.total_swaps || 0;
        statVolume.textContent = `$${(data.stats.total_volume || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
        statGas.textContent = `${(data.stats.eth_gas_spent || 0).toFixed(4)} ETH`;
        
        if (data.stats.transactions && data.stats.transactions.length > 0) {
          renderTransactions(data.stats.transactions);
        }
      }
    } catch (err) {
      console.error("Error fetching status:", err);
    }
  }

  async function fetchBalances() {
    try {
      const res = await fetch("/api/balances");
      const data = await res.json();
      if (data.balances) {
        balUSDC.textContent = (data.balances.USDC || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 4});
        balUSDT.textContent = (data.balances.USDT || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 4});
        balUSDZ.textContent = (data.balances.USDZ || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 4});
        balPYUSD.textContent = (data.balances.PYUSD || 0).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 4});
        balETH.textContent = (data.balances.ETH || 0).toFixed(4);
      }
    } catch (err) {
      console.error("Error fetching balances:", err);
    }
  }

  async function fetchConfig() {
    try {
      const res = await fetch("/api/config");
      const data = await res.json();
      if (data.RPC_URL) inputRpcUrl.value = data.RPC_URL;
      if (data.PRIVATE_KEY) inputPrivateKey.placeholder = data.PRIVATE_KEY;
    } catch (err) {
      console.error("Error fetching config:", err);
    }
  }

  // ── SSE Live Console Stream ──────────────────────────────────────────────
  function initLogStream() {
    if (eventSource) eventSource.close();
    eventSource = new EventSource("/api/stream-logs");

    eventSource.onmessage = (event) => {
      try {
        const entry = JSON.parse(event.data);
        if (entry.keepalive) return;
        appendLogLine(entry);
      } catch (e) {}
    };

    eventSource.onerror = () => {
      setTimeout(initLogStream, 5000);
    };
  }

  function appendLogLine(entry) {
    const line = document.createElement("div");
    line.className = `log-line ${entry.type || "info"}`;
    
    const timeSpan = document.createElement("span");
    timeSpan.className = "timestamp";
    timeSpan.textContent = `[${entry.timestamp || "LOG"}]`;

    const msgSpan = document.createElement("span");
    msgSpan.className = "message";
    msgSpan.textContent = entry.text;

    line.appendChild(timeSpan);
    line.appendChild(msgSpan);

    terminalBox.appendChild(line);

    if (chkAutoScroll.checked) {
      terminalBox.scrollTop = terminalBox.scrollHeight;
    }

    if (entry.text && (entry.text.includes("SWAP COMPLETE") || entry.text.includes("confirmed"))) {
      fetchBalances();
      fetchStatus();
    }
  }

  function addLog(text, type = "info") {
    appendLogLine({ timestamp: new Date().toLocaleTimeString(), text: text, type: type });
  }

  function renderTransactions(txs) {
    if (!txs || txs.length === 0) return;
    txTableBody.innerHTML = "";

    txs.forEach(tx => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${tx.timestamp}</td>
        <td><strong>${tx.from} &rarr; ${tx.to}</strong></td>
        <td>${tx.amount}</td>
        <td><span class="status-dot green"></span> Confirmed</td>
        <td><a href="${tx.explorer_url}" target="_blank" class="tx-link">View Tx <i class="fa-solid fa-arrow-up-right-from-square"></i></a></td>
      `;
      txTableBody.appendChild(tr);
    });
  }

  // ── Button Handlers ──────────────────────────────────────────────────────
  btnStartBot.addEventListener("click", async () => {
    const payload = {
      mode: currentMode,
      interval: parseInt(inputInterval.value, 10) || 30,
      from_token: selectFromToken.value,
      to_token: selectToToken.value,
      min_amount: parseFloat(inputMinAmount.value) || 1.0,
      max_amount: parseFloat(inputMaxAmount.value) || 5.0,
      amount: parseFloat(inputMinAmount.value) || 1.0
    };

    try {
      const res = await fetch("/api/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      showToast(data.message, res.ok ? "success" : "error");
      fetchStatus();
    } catch (err) {
      showToast("Failed to start bot engine.", "error");
    }
  });

  btnStopBot.addEventListener("click", async () => {
    // Immediately flip UI state to IDLE & switch buttons
    isRunning = false;
    engineStatusBadge.className = "status-badge engine-status idle";
    engineStatusText.textContent = "IDLE";
    btnStartBot.classList.remove("hidden");
    btnStopBot.classList.add("hidden");

    try {
      const res = await fetch("/api/stop", { method: "POST" });
      const data = await res.json();
      showToast(data.message, "info");
      fetchStatus();
    } catch (err) {
      showToast("Failed to stop bot.", "error");
    }
  });

  btnSaveConfig.addEventListener("click", async () => {
    const payload = {};
    if (inputPrivateKey.value.trim()) payload.PRIVATE_KEY = inputPrivateKey.value.trim();
    if (inputRpcUrl.value.trim()) payload.RPC_URL = inputRpcUrl.value.trim();

    try {
      const res = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      showToast(data.message, "success");
      inputPrivateKey.value = "";
      fetchConfig();
      fetchStatus();
      fetchBalances();
    } catch (err) {
      showToast("Failed to save configuration.", "error");
    }
  });

  toggleConfigHeader.addEventListener("click", () => {
    toggleConfigHeader.classList.toggle("open");
    configBody.classList.toggle("hidden");
  });

  btnRefreshBalances.addEventListener("click", () => {
    btnRefreshBalances.querySelector("i").classList.add("fa-spin");
    fetchBalances().then(() => {
      setTimeout(() => btnRefreshBalances.querySelector("i").classList.remove("fa-spin"), 500);
    });
  });

  btnClearLogs.addEventListener("click", () => {
    terminalBox.innerHTML = '<div class="log-line info"><span class="timestamp">[CLEARED]</span><span class="message">Terminal logs cleared.</span></div>';
  });

  function showToast(msg, type = "info") {
    const container = document.getElementById("toastContainer");
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.innerHTML = `<i class="fa-solid fa-circle-info"></i> <span>${msg}</span>`;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
  }

  // ── Init ─────────────────────────────────────────────────────────────────
  updateFormVisibility();
  fetchStatus();
  fetchBalances();
  fetchConfig();
  initLogStream();

  // Auto-refresh balances every 15 seconds
  setInterval(fetchBalances, 15000);
  setInterval(fetchStatus, 10000);
});
