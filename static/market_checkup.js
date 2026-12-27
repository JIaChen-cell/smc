(function () {
  const modal = document.getElementById("marketCheckupModal");
  const btnOpen = document.getElementById("btnOpenCheckup");
  const btnClose = document.getElementById("btnCloseCheckup");
  const btnRefresh = document.getElementById("btnRefreshCheckup");
  const spinner = document.getElementById("checkupSpinner");
  const badge = document.getElementById("checkupBadge");
  const meta = document.getElementById("checkupMeta");
  const content = document.getElementById("checkupContent");

  if (!modal || !btnOpen || !content) return;

  const LS_MACRO_NOTE = "smc_checkup_macro_note";
  const LS_CATALYST_NOTE = "smc_checkup_catalyst_note";
  const LS_CONCLUSION = "smc_checkup_conclusion";
  const LS_HISTORY = "smc_checkup_history_v1";

  let lastData = null;
  let hasLoadedOnce = false;
  let sectorMode = "1d"; // "1d" | "5d"

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toneBadgeClass(tone) {
    if (tone === "bull") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
    if (tone === "bear") return "bg-rose-500/15 text-rose-300 border-rose-500/30";
    if (tone === "warn") return "bg-amber-500/15 text-amber-300 border-amber-500/30";
    return "bg-sky-500/15 text-sky-300 border-sky-500/30";
  }

  function fmtSigned(num, suffix = "") {
    if (num === null || num === undefined || Number.isNaN(Number(num))) return "--";
    const n = Number(num);
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(2)}${suffix}`;
  }

  function fmtBps(num) {
    if (num === null || num === undefined || Number.isNaN(Number(num))) return "--";
    const n = Number(num);
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(1)} bps`;
  }

  function jumpToChart(symbol, tf = "1d") {
    const symInput = document.getElementById("inputSymbol");
    const tfBtn = document.querySelector(`.tf-btn[data-tf="${tf}"]`);
    const analyzeBtn = document.getElementById("btnAnalyze");
    modal.classList.add("hidden");
    if (symInput) symInput.value = String(symbol || "").toUpperCase();
    if (tfBtn) tfBtn.click();
    if (analyzeBtn) analyzeBtn.click();
  }

  function loadHistory() {
    try {
      const raw = JSON.parse(localStorage.getItem(LS_HISTORY) || "[]");
      return Array.isArray(raw) ? raw : [];
    } catch (_) {
      return [];
    }
  }

  function saveHistory(list) {
    localStorage.setItem(LS_HISTORY, JSON.stringify(list.slice(0, 20)));
  }

  function renderFvgChip(z, side) {
    const isBull = side === "bull";
    if (z.in_zone) {
      return `<span class="inline-block px-2 py-0.5 rounded bg-amber-500/20 border border-amber-400/50 text-amber-200 font-mono-num text-[11px] font-semibold">测试中 ${isBull ? "支撑" : "阻力"} $${z.low.toFixed(2)}–$${z.high.toFixed(2)} (缺口内)</span>`;
    }
    const cls = isBull
      ? "bg-emerald-500/10 border-emerald-500/25 text-emerald-300"
      : "bg-rose-500/10 border-rose-500/25 text-rose-300";
    return `<span class="inline-block px-2 py-0.5 rounded border font-mono-num text-[11px] ${cls}">${isBull ? "支撑" : "阻力"} $${z.low.toFixed(2)}–$${z.high.toFixed(2)} (${fmtSigned(z.dist_pct, "%")})</span>`;
  }

  function renderQqqRuler(idx, qRef) {
    if (!idx || !idx.ok || !idx.price) return "";
    const cur = Number(idx.price);
    const low20 = Number(idx.swing_low_20d || cur * 0.95);
    const high20 = Number(idx.swing_high_20d || cur * 1.05);
    const bull0 = (idx.fvg_bullish && idx.fvg_bullish[0]) || null;
    const bear0 = (idx.fvg_bearish && idx.fvg_bearish[0]) || null;

    const pts = [cur, low20, high20];
    if (bull0) { pts.push(Number(bull0.low), Number(bull0.high)); }
    if (bear0) { pts.push(Number(bear0.low), Number(bear0.high)); }
    const rawMin = Math.min(...pts);
    const rawMax = Math.max(...pts);
    const span = Math.max(1, rawMax - rawMin);
    const pad = span * 0.06;
    const minP = rawMin - pad;
    const maxP = rawMax + pad;
    const pct = (val) => Math.max(0, Math.min(100, ((Number(val) - minP) / (maxP - minP)) * 100));

    const curPct = pct(cur);
    const low20Pct = pct(low20);
    const high20Pct = pct(high20);
    const bullHtml = bull0 ? (() => {
      const l = pct(bull0.low);
      const r = pct(bull0.high);
      return `<div class="absolute top-0 bottom-0 rounded bg-emerald-500/35 border border-emerald-400/60" style="left:${l.toFixed(2)}%;width:${Math.max(1.5, r - l).toFixed(2)}%" title="支撑 FVG $${Number(bull0.low).toFixed(2)}–$${Number(bull0.high).toFixed(2)}"></div>`;
    })() : "";
    const bearHtml = bear0 ? (() => {
      const l = pct(bear0.low);
      const r = pct(bear0.high);
      return `<div class="absolute top-0 bottom-0 rounded bg-rose-500/35 border border-rose-400/60" style="left:${l.toFixed(2)}%;width:${Math.max(1.5, r - l).toFixed(2)}%" title="阻力 FVG $${Number(bear0.low).toFixed(2)}–$${Number(bear0.high).toFixed(2)}"></div>`;
    })() : "";

    const rangePos = high20 > low20 ? Math.round(Math.max(0, Math.min(100, ((cur - low20) / (high20 - low20)) * 100))) : 50;
    const distSupTxt = bull0
      ? (bull0.in_zone ? "已回踩支撑缺口内" : `距支撑 ${fmtSigned(bull0.dist_pct, "%")}`)
      : `距20D低 ${fmtSigned(((low20 - cur) / cur) * 100, "%")}`;
    const distResTxt = bear0
      ? (bear0.in_zone ? "正在阻力缺口内" : `距阻力 ${fmtSigned(bear0.dist_pct, "%")}`)
      : `距20D高 ${fmtSigned(((high20 - cur) / cur) * 100, "%")}`;
    const qqmTag = qRef ? ` · ${esc(qRef.symbol || "REF")} $${Number(qRef.price).toFixed(2)}` : "";

    return `
      <div class="p-2.5 rounded-lg bg-slate-950/90 border border-slate-800 space-y-1.5">
        <div class="flex flex-wrap items-center justify-between gap-2 text-[10px]">
          <span class="text-slate-300 font-semibold">${esc(idx.symbol)} 关键位标尺<span class="text-cyan-300 font-mono-num">${qqmTag}</span></span>
          <span class="text-slate-400 font-mono-num">20D 区间 <span class="text-white font-semibold">${rangePos}%</span> 位 · ${distSupTxt} · ${distResTxt}</span>
        </div>
        <div class="relative h-3.5 rounded-full bg-slate-900 border border-slate-700/80 overflow-visible">
          ${bullHtml}
          ${bearHtml}
          <div class="absolute top-0 bottom-0 w-0.5 bg-slate-400/70" style="left:${low20Pct.toFixed(2)}%" title="20D 低点 $${low20.toFixed(2)}"></div>
          <div class="absolute top-0 bottom-0 w-0.5 bg-slate-400/70" style="left:${high20Pct.toFixed(2)}%" title="20D 高点 $${high20.toFixed(2)}"></div>
          <div class="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full bg-cyan-400 border-2 border-slate-950 shadow shadow-cyan-400/70" style="left:${curPct.toFixed(2)}%" title="现价 $${cur.toFixed(2)}"></div>
        </div>
        <div class="flex items-center justify-between text-[9px] font-mono-num text-slate-500">
          <span>20D低 $${low20.toFixed(0)}</span>
          <span class="flex items-center gap-2">
            <span class="inline-flex items-center gap-1 text-emerald-400"><span class="w-2 h-1.5 rounded-sm bg-emerald-500/50 border border-emerald-400/60 inline-block"></span>支撑FVG</span>
            <span class="inline-flex items-center gap-1 text-cyan-300"><span class="w-2 h-2 rounded-full bg-cyan-400 inline-block"></span>现价</span>
            <span class="inline-flex items-center gap-1 text-rose-400"><span class="w-2 h-1.5 rounded-sm bg-rose-500/50 border border-rose-400/60 inline-block"></span>阻力FVG</span>
          </span>
          <span>20D高 $${high20.toFixed(0)}</span>
        </div>
      </div>
    `;
  }

  function buildDivergenceAlerts(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const tSync = data.tech_sync || null;
    const s = data.sectors || {};
    const alerts = [];

    if (m.yield_pct != null && v.vix != null && m.yield_pct >= 4.75 && v.vix < 16) {
      alerts.push(`10Y 高位紧绷（${Number(m.yield_pct).toFixed(2)}%），但 VIX 偏低（${Number(v.vix).toFixed(2)}）→ 市场可能低估波动，防突发回撤`);
    }
    if (qqq.ok && qqq.change_pct > 0 && tSync && tSync.smh && tSync.smh.chg_1d < 0) {
      alerts.push(`QQQ 当日上涨（${fmtSigned(qqq.change_pct, "%")}），但 SMH 走弱（${fmtSigned(tSync.smh.chg_1d, "%")}）→ 芯片未跟涨，谨慎追高`);
    }
    if (qqq.ok && qqq.change_pct > 0 && String(s.style_summary || "").includes("防御")) {
      alerts.push(`指数上涨但防御板块占优 → 资金偏避险，留意轮动切换`);
    }
    if (qqq.ok && qqq.change_pct < -0.1 && v.change != null && v.change < 0) {
      alerts.push(`QQQ 下跌（${fmtSigned(qqq.change_pct, "%")}）但 VIX 回落（${fmtSigned(v.change)}）→ 抛压暂未触发恐慌，偏技术性回踩`);
    }
    if (qqq.ok && spy.ok && Math.abs(qqq.change_pct) >= 0.2 && Math.abs(spy.change_pct) >= 0.2 && qqq.change_pct * spy.change_pct < 0) {
      alerts.push(`QQQ（${fmtSigned(qqq.change_pct, "%")}）与 SPY（${fmtSigned(spy.change_pct, "%")}）当日分化 → 留意成长/权重切换`);
    }
    const qBear0 = (qqq.fvg_bearish && qqq.fvg_bearish[0]) || null;
    if (qBear0 && qBear0.in_zone) {
      alerts.push(`QQQ 正处于上方阻力 FVG（$${Number(qBear0.low).toFixed(2)}–$${Number(qBear0.high).toFixed(2)}）内 → 放量站稳前不宜追高`);
    }
    return alerts;
  }

  function renderOverviewBanner(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const tSync = data.tech_sync || null;

    const checks = [];
    let score = 0;
    let bullCnt = 0;

    // 1. 10Y
    if (m.yield_pct != null) {
      if (m.yield_pct < 4.30) { checks.push({ k: "10Y", txt: `${m.yield_pct.toFixed(2)}% 偏松`, tone: "bull" }); score += 1; bullCnt += 1; }
      else if (m.yield_pct < 4.75) { checks.push({ k: "10Y", txt: `${m.yield_pct.toFixed(2)}% 中性`, tone: "warn" }); }
      else { checks.push({ k: "10Y", txt: `${m.yield_pct.toFixed(2)}% 紧绷`, tone: "bear" }); score -= 1; }
    }
    // 2. VIX
    if (v.vix != null) {
      if (v.vix >= 14 && v.vix < 18) { checks.push({ k: "VIX", txt: `${v.vix.toFixed(2)} 淡定`, tone: "bull" }); score += 1; bullCnt += 1; }
      else if (v.vix >= 25) { checks.push({ k: "VIX", txt: `${v.vix.toFixed(2)} 恐慌`, tone: "bear" }); score -= 1; }
      else { checks.push({ k: "VIX", txt: `${v.vix.toFixed(2)} 谨慎`, tone: "warn" }); }
    }
    // 3. QQQ 结构
    if (qqq.ok) {
      const tr = String(qqq.trend || "");
      if (tr.includes("多头") || tr.includes("偏多")) { checks.push({ k: "QQQ", txt: tr, tone: "bull" }); score += 1; bullCnt += 1; }
      else { checks.push({ k: "QQQ", txt: tr || "偏弱", tone: "bear" }); score -= 1; }
    }
    // 4. SMH / XLK
    if (tSync) {
      const tone = tSync.tone === "bull" ? "bull" : tSync.tone === "bear" ? "bear" : "warn";
      checks.push({ k: "科技共振", txt: tSync.label.replace("半导体/科技", "科技"), tone });
      if (tone === "bull") { score += 1; bullCnt += 1; }
      else if (tone === "bear") { score -= 1; }
    }

    let lightEmoji = "🟡";
    let statusLabel = "震荡等待";
    let actionLabel = (qqq.ok && qqq.drawdown_pct <= -10) ? "已入回撤档，可分批低吸" : "管住手等回踩关键位";
    let wrapCls = "from-amber-950/55 via-slate-950 to-slate-950 border-amber-500/35";
    let titleCls = "text-amber-200";
    if (bullCnt >= 3) {
      lightEmoji = "🟢";
      statusLabel = "顺风进攻";
      actionLabel = "按计划定投 / 顺势跟进";
      wrapCls = "from-emerald-950/55 via-slate-950 to-slate-950 border-emerald-500/35";
      titleCls = "text-emerald-200";
    } else if (score <= -2 || (checks.length >= 3 && bullCnt === 0)) {
      lightEmoji = "🔴";
      statusLabel = "逆风防守";
      actionLabel = "控仓观望 / 等企稳信号";
      wrapCls = "from-rose-950/55 via-slate-950 to-slate-950 border-rose-500/35";
      titleCls = "text-rose-200";
    }

    const pillsHtml = checks.map(c => `
      <span class="px-2 py-0.5 rounded-full text-[10px] font-medium border ${toneBadgeClass(c.tone)}">${esc(c.k)} · ${esc(c.txt)}</span>
    `).join("");

    const alerts = buildDivergenceAlerts(data);
    const alertsHtml = alerts.length ? `
      <div class="p-2.5 rounded-xl bg-amber-950/40 border border-amber-500/35 space-y-1">
        <div class="text-[10px] font-bold text-amber-300">⚠ 指标打架提醒（${alerts.length}）</div>
        ${alerts.map(a => `<div class="text-[11px] text-amber-100/90 leading-snug">• ${esc(a)}</div>`).join("")}
      </div>
    ` : "";

    return `
      <div class="space-y-2.5">
        <div class="p-3.5 rounded-2xl bg-gradient-to-r ${wrapCls} border flex flex-wrap items-center justify-between gap-2.5">
          <div class="flex flex-wrap items-center gap-2.5">
            <span class="text-base leading-none">${lightEmoji}</span>
            <span class="text-sm font-bold ${titleCls}">${statusLabel}</span>
            <span class="text-[11px] font-mono-num text-slate-400">(${bullCnt}/${checks.length || 4} 项偏多)</span>
            <span class="px-2.5 py-0.5 rounded-lg bg-slate-900/90 border border-slate-700/80 text-[11px] font-semibold text-white">本周动作：${actionLabel}</span>
          </div>
          <div class="flex flex-wrap items-center gap-1.5">${pillsHtml}</div>
        </div>
        ${alertsHtml}
      </div>
    `;
  }

  function computeEtfAllocation(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const tSync = data.tech_sync || null;

    let score = 0;
    let bullCnt = 0;
    let totalChecks = 0;
    if (m.yield_pct != null) {
      totalChecks += 1;
      if (m.yield_pct < 4.30) { score += 1; bullCnt += 1; }
      else if (m.yield_pct >= 4.75) { score -= 1; }
    }
    if (v.vix != null) {
      totalChecks += 1;
      if (v.vix >= 14 && v.vix < 18) { score += 1; bullCnt += 1; }
      else if (v.vix >= 25) { score -= 1; }
    }
    if (qqq.ok) {
      totalChecks += 1;
      const tr = String(qqq.trend || "");
      if (tr.includes("多头") || tr.includes("偏多")) { score += 1; bullCnt += 1; }
      else { score -= 1; }
    }
    if (tSync) {
      totalChecks += 1;
      if (tSync.tone === "bull") { score += 1; bullCnt += 1; }
      else if (tSync.tone === "bear") { score -= 1; }
    }

    let regime = "震荡均衡";
    let qqqm = 60, spym = 25, cash = 15;
    const reasons = [];

    if (bullCnt >= 3) {
      regime = "顺风进攻";
      qqqm = 70; spym = 25; cash = 5;
      reasons.push("多因子偏顺风");
    } else if (score <= -2 || (totalChecks >= 3 && bullCnt === 0)) {
      regime = "逆风防守";
      qqqm = 45; spym = 25; cash = 30;
      reasons.push("多因子偏逆风，提高机动现金防守");
    } else {
      reasons.push("局势震荡等待");
    }

    const dd = qqq.ok && qqq.drawdown_pct != null ? Number(qqq.drawdown_pct) : 0;
    if (dd <= -15) {
      const shift = Math.min(10, cash - 5);
      if (shift > 0) { qqqm += shift; cash -= shift; reasons.push(`QQQ 回撤 ${fmtSigned(dd, "%")} 进强化档(+${shift}% QQQM)`); }
    } else if (dd <= -10) {
      const shift = Math.min(5, cash - 5);
      if (shift > 0) { qqqm += shift; cash -= shift; reasons.push(`QQQ 回撤 ${fmtSigned(dd, "%")} 进加仓档(+${shift}% QQQM)`); }
    }

    if (m.yield_pct != null && v.vix != null && m.yield_pct >= 4.75 && v.vix < 16) {
      reasons.push("高利率+低VIX背离，保留现金等回调");
    }

    // 保证总和严格为 100%
    const sum = qqqm + spym + cash;
    if (sum !== 100) cash += (100 - sum);

    return {
      regime,
      reasons,
      items: [
        { symbol: "QQQM", role: "核心进攻", pct: qqqm, barCls: "bg-cyan-500", txtCls: "text-cyan-300", refPrice: data.qqqm_ref?.price, jump: true },
        { symbol: "SPYM", role: "大盘压舱", pct: spym, barCls: "bg-emerald-500", txtCls: "text-emerald-300", refPrice: data.spym_ref?.price, jump: true },
        { symbol: "CASH", name: "现金(机动)", role: "等回调弹药", pct: cash, barCls: "bg-slate-500", txtCls: "text-slate-300", refPrice: null, jump: false },
      ],
    };
  }

  function renderEtfAllocationCard(data) {
    const alloc = computeEtfAllocation(data);
    const barHtml = alloc.items.map(it =>
      `<div class="h-full ${it.barCls} transition-all" style="width:${it.pct}%" title="${esc(it.name || it.symbol)} ${it.pct}%"></div>`
    ).join("");

    const cardsHtml = alloc.items.map(it => {
      const label = it.name || it.symbol;
      const priceTxt = it.refPrice != null ? `$${Number(it.refPrice).toFixed(2)}` : "保留机动";
      const inner = `
        <div class="flex items-center justify-between gap-1 text-[10px]">
          <span class="font-bold font-mono-num ${it.txtCls}">${esc(label)}</span>
          <span class="text-slate-500">${esc(it.role)}</span>
        </div>
        <div class="flex items-baseline justify-between gap-1 mt-0.5">
          <span class="text-lg font-bold font-mono-num text-white">${it.pct}%</span>
          <span class="text-[10px] font-mono-num text-slate-400">${priceTxt}</span>
        </div>
      `;
      if (it.jump) {
        return `<button type="button" data-jump-sym="${esc(it.symbol)}" class="btn-jump-chart text-left p-2.5 rounded-xl bg-slate-900/90 hover:bg-slate-800/90 border border-slate-800 transition cursor-pointer">${inner}</button>`;
      }
      return `<div class="p-2.5 rounded-xl bg-slate-900/60 border border-slate-800/80">${inner}</div>`;
    }).join("");

    return `
      <div class="p-3.5 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h3 class="text-xs font-bold text-white">参考 ETF 配置建议</h3>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">极简双核 · ${esc(alloc.regime)}</span>
          </div>
          <span class="text-[10px] text-slate-400">${esc(alloc.reasons.join(" · "))}</span>
        </div>
        <div class="h-2.5 w-full rounded-full overflow-hidden bg-slate-900 flex gap-0.5">${barHtml}</div>
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-2">${cardsHtml}</div>
        <div class="text-[10px] text-slate-500">仅作量化参考，不构成投资建议；点击 QQQM / SPYM 可直接切换日线。极简双核仅保留两只核心 ETF 与机动现金，减少固定手续费损耗并避开高股息预扣税。</div>
      </div>
    `;
  }

  function renderIndexBlock(idx, extra = null) {
    if (!idx || !idx.ok) {
      return `<div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800 text-xs text-slate-500">暂未获取到数据</div>`;
    }
    const chgCls = idx.change_pct >= 0 ? "text-emerald-400" : "text-rose-400";
    const ddCls = idx.drawdown_pct <= -10 ? "text-rose-400" : idx.drawdown_pct <= -5 ? "text-amber-300" : "text-emerald-300";
    const tierCls = idx.drawdown_pct <= -10
      ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
      : idx.drawdown_pct <= -5
        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
        : "bg-slate-800 text-slate-400 border-slate-700";

    const bullHtml = (idx.fvg_bullish && idx.fvg_bullish.length)
      ? idx.fvg_bullish.map(z => renderFvgChip(z, "bull")).join(" ")
      : `<span class="text-slate-500 text-[11px]">近期无明显未回补看涨 FVG</span>`;

    const bearHtml = (idx.fvg_bearish && idx.fvg_bearish.length)
      ? idx.fvg_bearish.map(z => renderFvgChip(z, "bear")).join(" ")
      : `<span class="text-slate-500 text-[11px]">近期无明显未回补看跌 FVG</span>`;

    const qRef = extra && (extra.ref || extra.qqqm_ref);
    const qqqmStripHtml = qRef ? `
      <div class="p-2 rounded-lg bg-cyan-950/30 border border-cyan-500/25 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[10px]">
        <div class="flex items-baseline gap-1.5">
          <span class="font-bold text-cyan-300 font-mono-num">${esc(qRef.symbol || "ETF")} 对应价</span>
          <span class="font-semibold text-white font-mono-num">$${qRef.price.toFixed(2)}</span>
          <span class="font-mono-num ${qRef.chg_1d >= 0 ? "text-emerald-400" : "text-rose-400"}">${fmtSigned(qRef.chg_1d, "%")}</span>
        </div>
        <div class="flex flex-wrap items-center gap-2 font-mono-num text-slate-300">
          ${qRef.bull_fvg ? `<span class="text-emerald-300">支撑 $${qRef.bull_fvg.low.toFixed(2)}–$${qRef.bull_fvg.high.toFixed(2)}</span>` : ""}
          ${qRef.bear_fvg ? `<span class="text-rose-300">阻力 $${qRef.bear_fvg.low.toFixed(2)}–$${qRef.bear_fvg.high.toFixed(2)}</span>` : ""}
          <span class="text-slate-400">20D $${qRef.swing_low_20d.toFixed(0)}/$${qRef.swing_high_20d.toFixed(0)}</span>
        </div>
      </div>
    ` : "";

    const tSync = extra && (extra.sync || extra.tech_sync);
    const syncSymA = (tSync && tSync.sym_a) || "SMH";
    const syncSymB = (tSync && tSync.sym_b) || "XLK";
    const syncA = tSync ? (tSync.a || tSync.smh) : null;
    const syncB = tSync ? (tSync.b || tSync.xlk) : null;
    const techSyncStripHtml = (tSync && syncA && syncB) ? `
      <div class="p-2 rounded-lg bg-slate-950/80 border border-slate-800 flex flex-wrap items-center justify-between gap-2 text-[10px]">
        <div class="flex items-center gap-1.5">
          <span class="text-slate-400">${esc(syncSymA)} / ${esc(syncSymB)} 同步</span>
          <span class="px-2 py-0.5 rounded-full font-semibold border ${toneBadgeClass(tSync.tone)}">${esc(tSync.label)}</span>
        </div>
        <div class="flex flex-wrap items-center gap-2.5 font-mono-num">
          <span class="text-slate-300">${esc(syncSymA)} <span class="${syncA.chg_1d >= 0 ? "text-emerald-400" : "text-rose-400"}">${fmtSigned(syncA.chg_1d, "%")}</span> <span class="text-slate-500">(5D ${fmtSigned(syncA.chg_5d, "%")})</span></span>
          <span class="text-slate-300">${esc(syncSymB)} <span class="${syncB.chg_1d >= 0 ? "text-emerald-400" : "text-rose-400"}">${fmtSigned(syncB.chg_1d, "%")}</span> <span class="text-slate-500">(5D ${fmtSigned(syncB.chg_5d, "%")})</span></span>
        </div>
      </div>
    ` : "";

    return `
      <div class="p-3 rounded-xl bg-slate-900/85 border border-slate-800 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-baseline gap-2">
            <span class="text-sm font-bold text-white font-mono-num">${esc(idx.symbol)}</span>
            <span class="text-sm font-semibold text-slate-200 font-mono-num">$${idx.price.toFixed(2)}</span>
            <span class="text-xs font-semibold font-mono-num ${chgCls}">${fmtSigned(idx.change_pct, "%")}</span>
          </div>
          <div class="flex items-center gap-1.5">
            <span class="px-2 py-0.5 rounded-full text-[10px] font-medium border ${tierCls}">${esc(idx.drawdown_tier || "常规区")}</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-300 border border-slate-700">${esc(idx.trend)}</span>
            <button type="button" data-jump-sym="${esc(idx.symbol)}" class="btn-jump-chart px-2 py-0.5 rounded-lg bg-sky-600/80 hover:bg-sky-500 text-white text-[10px] font-semibold transition cursor-pointer">看日线</button>
          </div>
        </div>

        <div class="grid grid-cols-3 gap-2 text-[11px]">
          <div class="p-2 rounded-lg bg-slate-950/80 border border-slate-800/80">
            <div class="text-slate-500">距52周高点</div>
            <div class="font-bold font-mono-num ${ddCls}">${fmtSigned(idx.drawdown_pct, "%")}</div>
          </div>
          <div class="p-2 rounded-lg bg-slate-950/80 border border-slate-800/80">
            <div class="text-slate-500">20日低/高</div>
            <div class="font-semibold font-mono-num text-slate-200">$${idx.swing_low_20d.toFixed(0)} / $${idx.swing_high_20d.toFixed(0)}</div>
          </div>
          <div class="p-2 rounded-lg bg-slate-950/80 border border-slate-800/80">
            <div class="text-slate-500">MA20 / MA50</div>
            <div class="font-semibold font-mono-num text-slate-200">$${idx.ma20.toFixed(0)} / $${idx.ma50.toFixed(0)}</div>
          </div>
        </div>

        <div class="space-y-1">
          <div class="flex flex-wrap gap-1.5">${bullHtml}</div>
          <div class="flex flex-wrap gap-1.5">${bearHtml}</div>
        </div>

        ${renderQqqRuler(idx, qRef)}
        ${qqqmStripHtml}
        ${techSyncStripHtml}
      </div>
    `;
  }

  function renderSectorBars(sectors) {
    const rawRows = (sectors && sectors.rows) ? sectors.rows : [];
    if (!rawRows.length) {
      return {
        html: `<div class="text-xs text-slate-500 py-4 text-center">暂未获取到板块 ETF 数据</div>`,
        summary: "--",
      };
    }
    const key = sectorMode === "5d" ? "chg_5d" : "chg_1d";
    const sorted = [...rawRows].sort((a, b) => (b[key] || 0) - (a[key] || 0));
    const maxAbs = Math.max(1.0, ...sorted.map(r => Math.abs(r[key] || 0)));
    const html = sorted.map(r => {
      const val = r[key] || 0;
      const pos = val >= 0;
      const widthPct = Math.min(100, Math.round((Math.abs(val) / maxAbs) * 100));
      const barCls = pos ? "bg-emerald-500/80" : "bg-rose-500/80";
      const txtCls = pos ? "text-emerald-400" : "text-rose-400";
      const altTxt = sectorMode === "5d" ? `1D ${fmtSigned(r.chg_1d, "%")}` : `5D ${fmtSigned(r.chg_5d, "%")}`;
      return `
        <button type="button" data-jump-sym="${esc(r.symbol)}" class="btn-jump-chart w-full grid grid-cols-12 items-center gap-2 text-[11px] hover:bg-slate-900/90 rounded-lg px-1 py-0.5 transition text-left cursor-pointer" title="点击切换主图查看 ${esc(r.symbol)} 日线">
          <div class="col-span-4 sm:col-span-3 truncate">
            <span class="font-bold text-slate-200 font-mono-num">${esc(r.symbol)}</span>
            <span class="text-slate-400 ml-1">${esc(r.name)}</span>
          </div>
          <div class="col-span-5 sm:col-span-5 h-2.5 rounded-full bg-slate-800/90 overflow-hidden">
            <div class="h-full rounded-full ${barCls}" style="width:${widthPct}%"></div>
          </div>
          <div class="col-span-3 sm:col-span-4 text-right font-mono-num font-semibold ${txtCls}">
            ${fmtSigned(val, "%")}
            <span class="text-[10px] text-slate-500 font-normal ml-1 hidden sm:inline">${altTxt}</span>
          </div>
        </button>
      `;
    }).join("");
    const summary = sectorMode === "5d" ? (sectors.style_summary_5d || sectors.style_summary || "--") : (sectors.style_summary || "--");
    return { html, summary };
  }

  function renderHistoryList() {
    const list = loadHistory();
    if (!list.length) {
      return `<div class="text-[11px] text-slate-500 py-2">暂无历史记录。每次开盘前点「保存本期记录」，下周就能对照复盘。</div>`;
    }
    return list.map((rec, idx) => `
      <div class="p-2.5 rounded-xl bg-slate-900/80 border border-slate-800 flex flex-col gap-1.5">
        <div class="flex flex-wrap items-center justify-between gap-2 text-[10px]">
          <div class="flex flex-wrap items-center gap-1.5 font-mono-num">
            <span class="text-slate-200 font-semibold">${esc(rec.saved_at)}</span>
            <span class="px-1.5 py-0.2 rounded bg-slate-800 text-slate-300">10Y ${esc(rec.tnx)}</span>
            <span class="px-1.5 py-0.2 rounded bg-slate-800 text-slate-300">VIX ${esc(rec.vix)}</span>
            <span class="px-1.5 py-0.2 rounded bg-slate-800 text-slate-300">QQQ ${esc(rec.qqq_dd)}</span>
          </div>
          <div class="flex items-center gap-1.5">
            <button type="button" data-load-hist="${idx}" class="btn-load-hist px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-cyan-300 transition cursor-pointer">载入</button>
            <button type="button" data-del-hist="${idx}" class="btn-del-hist px-2 py-0.5 rounded bg-slate-800 hover:bg-rose-900/60 text-slate-400 hover:text-rose-300 transition cursor-pointer">删除</button>
          </div>
        </div>
        <div class="text-[11px] text-slate-200 leading-snug">${esc(rec.conclusion)}</div>
      </div>
    `).join("");
  }

  function buildMarkdownSnapshot(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const s = data.sectors || {};
    const leaders = (s.leaders || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、");
    const laggards = (s.laggards || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、");
    const auxTxt = (m.aux || []).map(a => `${a.name} ${a.price} (${fmtSigned(a.chg_1d, "%")})`).join(" | ");
    const macroNote = (document.getElementById("ckMacroNote")?.value || m.macro_note_auto || "").trim();
    const catNote = (document.getElementById("ckCatalystNote")?.value || "").trim();
    const conclusion = (document.getElementById("ckConclusion")?.value || data.conclusion_draft || "").trim();

    return [
      `# 市场体检表（${data.generated_at || ""}）`,
      `1. **宏观锚**：10Y 美债 ${m.yield_pct != null ? m.yield_pct.toFixed(3) + "%" : "--"}（${fmtBps(m.change_bps)}，${m.label || ""}）${auxTxt ? " | " + auxTxt : ""}${macroNote ? " | 备注：" + macroNote : ""}`,
      `2. **情绪温度计**：VIX ${v.vix != null ? v.vix.toFixed(2) : "--"}（${fmtSigned(v.change)}，20D均 ${v.ma20 != null ? v.ma20.toFixed(2) : "--"}，${v.label || ""}）`,
      `3. **趋势与关键位**：QQQ $${qqq.price ?? "--"}（距高点 ${fmtSigned(qqq.drawdown_pct, "%")}，${qqq.drawdown_tier || ""}，20D $${qqq.swing_low_20d ?? "--"}–$${qqq.swing_high_20d ?? "--"}） | SPY $${spy.price ?? "--"}（距高点 ${fmtSigned(spy.drawdown_pct, "%")}，${spy.drawdown_tier || ""}，20D $${spy.swing_low_20d ?? "--"}–$${spy.swing_high_20d ?? "--"}）`,
      `4. **板块强弱**：${s.style_summary || ""} | 领涨：${leaders || "--"} | 拖后腿：${laggards || "--"}`,
      `5. **近期催化**：${catNote || (data.catalysts_summary && data.catalysts_summary.headline_summary) || "无"}`,
      ``,
      `> **一句话结论**：${conclusion}`,
    ].join("\n");
  }

  function fmtFvgListForPrompt(list) {
    if (!Array.isArray(list) || !list.length) return "无";
    return list.map(z => {
      const tag = z.in_zone ? "【现价缺口内】" : `距现价 ${fmtSigned(z.dist_pct, "%")}`;
      return `$${Number(z.low).toFixed(2)}–$${Number(z.high).toFixed(2)}（${tag}，日期 ${z.date || "--"}）`;
    }).join("；");
  }

  function buildAiExportPrompt(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const qRef = data.qqqm_ref || null;
    const tSync = data.tech_sync || null;
    const s = data.sectors || {};
    const rows = Array.isArray(s.rows) ? s.rows : [];
    const rowsBy5d = [...rows].sort((a, b) => (b.chg_5d || 0) - (a.chg_5d || 0));
    const catSum = data.catalysts_summary || {};
    const catalysts = Array.isArray(data.catalysts) ? data.catalysts : [];
    const earnings = Array.isArray(data.upcoming_earnings) ? data.upcoming_earnings : [];

    const macroNote = (document.getElementById("ckMacroNote")?.value || m.macro_note_auto || "").trim();
    const catNote = (document.getElementById("ckCatalystNote")?.value || "").trim();
    const conclusion = (document.getElementById("ckConclusion")?.value || data.conclusion_draft || "").trim();

    const auxLines = (m.aux || []).length
      ? m.aux.map(a => `  - ${a.name}(${a.symbol})：${Number(a.price).toFixed(2)}（1D ${fmtSigned(a.chg_1d, "%")} / 5D ${fmtSigned(a.chg_5d, "%")}）`).join("\n")
      : "  - 暂无辅助宏观数据";

    const qqqmBlock = qRef
      ? [
          `  - **QQQM 实时对应价**：$${Number(qRef.price).toFixed(2)}（1D ${fmtSigned(qRef.chg_1d, "%")}，换算系数 ${qRef.ratio}）`,
          `  - QQQM 20日低/高：$${Number(qRef.swing_low_20d).toFixed(2)} / $${Number(qRef.swing_high_20d).toFixed(2)}`,
          qRef.bull_fvg ? `  - QQQM 支撑 FVG 对应：$${Number(qRef.bull_fvg.low).toFixed(2)}–$${Number(qRef.bull_fvg.high).toFixed(2)}${qRef.bull_fvg.in_zone ? "（缺口内）" : ""}` : null,
          qRef.bear_fvg ? `  - QQQM 阻力 FVG 对应：$${Number(qRef.bear_fvg.low).toFixed(2)}–$${Number(qRef.bear_fvg.high).toFixed(2)}${qRef.bear_fvg.in_zone ? "（缺口内）" : ""}` : null,
        ].filter(Boolean).join("\n")
      : "  - QQQM 对应价：暂未获取";

    const techSyncLine = tSync
      ? `  - **SMH / XLK 同步状态**：${tSync.label}（SMH 1D ${fmtSigned(tSync.smh.chg_1d, "%")} / 5D ${fmtSigned(tSync.smh.chg_5d, "%")}；XLK 1D ${fmtSigned(tSync.xlk.chg_1d, "%")} / 5D ${fmtSigned(tSync.xlk.chg_5d, "%")}）`
      : "  - SMH / XLK 同步状态：暂未获取";

    const sec1dTop = (s.leaders || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、") || "--";
    const sec1dBot = (s.laggards || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、") || "--";
    const sec5dTop = rowsBy5d.slice(0, 3).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_5d, "%")})`).join("、") || "--";
    const sec5dBot = rowsBy5d.slice(-3).reverse().map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_5d, "%")})`).join("、") || "--";

    const newsLines = catalysts.length
      ? catalysts.slice(0, 8).map((it, i) => {
          const tags = (it.zh_tags || []).join("/");
          const sent = it.sentiment === "bull" ? "偏多" : it.sentiment === "bear" ? "偏空" : "中性";
          return `  ${i + 1}. [${it.symbol}${tags ? " · " + tags : ""} · ${sent}] ${it.title}${it.published_at ? " (" + it.published_at + ")" : ""}`;
        }).join("\n")
      : "  - 暂无抓取新闻";

    const earnLine = earnings.length
      ? earnings.map(e => `${e.symbol} ${e.full_date || e.date}(${e.days_away}天后)`).join("、")
      : "未来 60 天内无重点成分股财报";

    return [
      `你现在是一位专注美股指数与科技成长的资深策略分析师，擅长结合宏观利率、波动率环境与 Smart Money Concepts（SMC / FVG）制定可执行、重风控的交易与定投计划。`,
      ``,
      `我的核心投资标的以 **QQQ / QQQM** 为主，**SPY** 仅作大盘强弱对照。请基于以下「5 分钟市场体检表」最新数据（生成时间：${data.generated_at || "--"}），给我一份直接能落地的盘面分析与行动方案。`,
      ``,
      `## 一、市场体检原始数据`,
      ``,
      `### 1. 宏观锚`,
      `- 10Y 美债收益率（^TNX）：${m.yield_pct != null ? m.yield_pct.toFixed(3) + "%" : "--"}（日 ${fmtBps(m.change_bps)} / 5D ${fmtBps(m.chg_5d_bps)} / 1M ${fmtBps(m.chg_1m_bps)}）→ ${m.label || "--"}`,
      auxLines,
      macroNote ? `- 我的宏观备注：${macroNote}` : null,
      ``,
      `### 2. 情绪温度计`,
      `- VIX 恐慌指数：${v.vix != null ? v.vix.toFixed(2) : "--"}（日变动 ${fmtSigned(v.change)} / ${fmtSigned(v.change_pct, "%")}，20D均 ${v.ma20 != null ? v.ma20.toFixed(2) : "--"}，3M区间 ${v.low_3m ?? "--"}–${v.high_3m ?? "--"}）→ ${v.label || "--"}`,
      ``,
      `### 3. 趋势与关键位（日线 SMC / FVG）`,
      `- **QQQ**（数据日期 ${qqq.as_of || "--"}）：现价 $${qqq.price ?? "--"}（1D ${fmtSigned(qqq.change_pct, "%")}），距52周高点 $${qqq.high_52w ?? "--"} 回撤 ${fmtSigned(qqq.drawdown_pct, "%")}（${qqq.drawdown_tier || "常规区"}），结构：${qqq.trend || "--"}`,
      `  - MA20 $${qqq.ma20 ?? "--"} / MA50 $${qqq.ma50 ?? "--"} / MA200 ${qqq.ma200 != null ? "$" + qqq.ma200 : "--"}｜20D低/高：$${qqq.swing_low_20d ?? "--"} / $${qqq.swing_high_20d ?? "--"}`,
      `  - 支撑 FVG（看涨）：${fmtFvgListForPrompt(qqq.fvg_bullish)}`,
      `  - 阻力 FVG（看跌）：${fmtFvgListForPrompt(qqq.fvg_bearish)}`,
      qqqmBlock,
      techSyncLine,
      `- **SPY 对照**：现价 $${spy.price ?? "--"}（1D ${fmtSigned(spy.change_pct, "%")}），回撤 ${fmtSigned(spy.drawdown_pct, "%")}（${spy.drawdown_tier || "常规区"}），结构：${spy.trend || "--"}`,
      `  - 20D低/高：$${spy.swing_low_20d ?? "--"} / $${spy.swing_high_20d ?? "--"}｜支撑 FVG：${fmtFvgListForPrompt(spy.fvg_bullish)}｜阻力 FVG：${fmtFvgListForPrompt(spy.fvg_bearish)}`,
      ``,
      `### 4. 板块强弱（12 个行业 ETF）`,
      `- 今日风格：${s.style_summary || "--"}`,
      `  - 今日领涨前 3：${sec1dTop}`,
      `  - 今日走弱后 3：${sec1dBot}`,
      `- 近 5 日风格：${s.style_summary_5d || s.style_summary || "--"}`,
      `  - 近 5 日领涨前 3：${sec5dTop}`,
      `  - 近 5 日走弱后 3：${sec5dBot}`,
      ``,
      `### 5. 近期催化与财报日历`,
      `- 中文总结：${catSum.headline_summary || "暂无新闻总结"}`,
      `- 重点成分股财报日历：${earnLine}`,
      catNote ? `- 我的催化备注：${catNote}` : null,
      newsLines,
      ``,
      `### 6. 我当前的「一句话结论」`,
      `> ${conclusion}`,
      ``,
      `## 二、请你按以下结构输出分析（重点围绕 QQQ / QQQM）`,
      ``,
      `1. **盘面定调（3 句话以内）**：结合 10Y 利率、VIX、SMH/XLK 共振状态与板块轮动，判断当下对 QQQ 是「顺风进攻 / 震荡等待 / 逆风防守」。`,
      `2. **QQQ / QQQM 执行矩阵（给出具体价位，不要模棱两可）**：`,
      `   - **Plan A（回踩低吸）**：回踩哪个区间 + 什么企稳确认信号才出手、失效位在哪；`,
      `   - **Plan B（突破跟随）**：站稳哪个价位 + 需要什么量能或板块配合；`,
      `   - **Plan C（跌破防守）**：跌破哪里说明结构转弱、应该暂停加仓或减风险。`,
      `3. **定投与加仓节奏**：结合当前 52W 回撤档位（${qqq.drawdown_tier || "常规区"}）和 VIX，给出本周是「按原计划定投 / 分批小幅加仓 / 保留现金等更深回调」的建议，并说明理由。`,
      `4. **关键风险清单（最多 3 条）**：指出最容易打脸多头或引发波动的宏观/财报/科技股分化因素。`,
      `5. **升级我的「一句话结论」**：帮我改写出一句更简洁、带明确 QQQ/QQQM 触发价位和纪律感的结论，方便我交易前直接抄进体检表。`,
      ``,
      `要求：直接给结论和具体数字，不讲空话和泛泛免责声明；若数据之间存在矛盾（例如大盘上涨但 SMH 走弱、或 10Y 偏高但 VIX 偏低），请明确点出来。`,
    ].filter(line => line !== null).join("\n");
  }

  function bindJumpButtons() {
    content.querySelectorAll(".btn-jump-chart").forEach(btn => {
      btn.addEventListener("click", () => {
        const sym = btn.getAttribute("data-jump-sym");
        if (sym) jumpToChart(sym, "1d");
      });
    });
  }

  function bindHistoryButtons() {
    content.querySelectorAll(".btn-load-hist").forEach(btn => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-load-hist"));
        const rec = loadHistory()[idx];
        if (!rec) return;
        const cEl = document.getElementById("ckConclusion");
        const mEl = document.getElementById("ckMacroNote");
        const kEl = document.getElementById("ckCatalystNote");
        if (cEl && rec.conclusion) { cEl.value = rec.conclusion; localStorage.setItem(LS_CONCLUSION, rec.conclusion); }
        if (mEl && rec.macro_note !== undefined) { mEl.value = rec.macro_note; localStorage.setItem(LS_MACRO_NOTE, rec.macro_note); }
        if (kEl && rec.cat_note !== undefined) { kEl.value = rec.cat_note; localStorage.setItem(LS_CATALYST_NOTE, rec.cat_note); }
      });
    });
    content.querySelectorAll(".btn-del-hist").forEach(btn => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-del-hist"));
        const list = loadHistory();
        list.splice(idx, 1);
        saveHistory(list);
        const histBox = document.getElementById("ckHistoryList");
        if (histBox) {
          histBox.innerHTML = renderHistoryList();
          bindHistoryButtons();
        }
      });
    });
  }

  function render(data) {
    lastData = data;
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const sectors = data.sectors || {};
    const catalysts = data.catalysts || [];
    const earnings = data.upcoming_earnings || [];

    const macroAuxHtml = (m.aux && m.aux.length)
      ? `<div class="grid grid-cols-3 gap-2 pt-0.5">${m.aux.map(a => `
          <div class="px-2 py-1.5 rounded-lg bg-slate-900/90 border border-slate-800 text-[10px]">
            <div class="text-slate-400 truncate">${esc(a.name)}</div>
            <div class="font-mono-num font-semibold text-slate-200">${a.price.toFixed(2)}</div>
            <div class="font-mono-num ${a.chg_1d >= 0 ? "text-emerald-400" : "text-rose-400"}">1D ${fmtSigned(a.chg_1d, "%")} · 5D ${fmtSigned(a.chg_5d, "%")}</div>
          </div>
        `).join("")}</div>`
      : "";

    const secView = renderSectorBars(sectors);

    const earningsHtml = earnings.length
      ? `<div class="flex flex-wrap items-center gap-1.5">
          <span class="text-[10px] text-slate-400 shrink-0">近期财报:</span>
          ${earnings.map(e => `<span class="px-2 py-0.5 rounded-full bg-indigo-500/15 border border-indigo-500/30 text-indigo-200 font-mono-num text-[10px]">${esc(e.symbol)} ${esc(e.date)} (${e.days_away}天)</span>`).join("")}
        </div>`
      : "";

    const catSummary = data.catalysts_summary || {};
    const catTopicsHtml = (catSummary.top_topics && catSummary.top_topics.length)
      ? catSummary.top_topics.map(t => `<span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-200 border border-slate-700">${esc(t.name)} ×${t.count}</span>`).join(" ")
      : "";
    const catSummaryCardHtml = `
      <div class="p-3 rounded-xl bg-cyan-950/35 border border-cyan-500/25 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="text-[11px] font-bold text-cyan-200">中文催化总结</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold border ${toneBadgeClass(catSummary.tone || "neutral")}">${esc(catSummary.tone_label || "多空交织")}</span>
            ${data.catalysts_source ? `<span class="text-[9px] text-slate-500 font-mono-num">源:${esc(data.catalysts_source)}</span>` : ""}
          </div>
          ${catSummary.total_count ? `<button id="btnApplyCatSummary" type="button" class="px-2 py-0.5 rounded-lg bg-cyan-600/80 hover:bg-cyan-500 text-white text-[10px] font-medium transition cursor-pointer">一键填入备注</button>` : ""}
        </div>
        <p class="text-[11px] text-slate-200 leading-relaxed">${esc(catSummary.headline_summary || "暂未生成新闻总结。")}</p>
        ${catTopicsHtml ? `<div class="flex flex-wrap gap-1.5">${catTopicsHtml}</div>` : ""}
        ${earningsHtml}
      </div>
    `;

    const newsHtml = catalysts.length
      ? catalysts.map(item => {
          const sentBadge = item.sentiment === "bull"
            ? `<span class="px-1.5 py-0.2 rounded text-[10px] font-semibold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">偏多</span>`
            : item.sentiment === "bear"
              ? `<span class="px-1.5 py-0.2 rounded text-[10px] font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/30">偏空</span>`
              : "";
          const zhTagsHtml = (item.zh_tags && item.zh_tags.length)
            ? item.zh_tags.map(tag => `<span class="px-1.5 py-0.2 rounded text-[10px] bg-slate-800 text-slate-300 border border-slate-700">${esc(tag)}</span>`).join(" ")
            : "";
          return `
            <div class="p-2.5 rounded-xl bg-slate-900/85 border border-slate-800/90 hover:border-slate-700 transition">
              <div class="flex flex-wrap items-center gap-1.5 mb-1">
                ${zhTagsHtml}
                ${sentBadge}
                <span class="ml-auto text-[10px] font-mono-num text-slate-500">${esc(item.symbol)}</span>
              </div>
              <div class="text-xs text-slate-200 leading-snug">
                ${item.is_key ? `<span class="inline-block px-1.5 py-0.2 mr-1 rounded text-[10px] font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30">重点</span>` : ""}
                ${item.link
                  ? `<a href="${esc(item.link)}" target="_blank" rel="noopener noreferrer" class="hover:text-sky-300 transition">${esc(item.title)}</a>`
                  : esc(item.title)}
              </div>
              <div class="mt-1 text-[10px] text-slate-500 flex items-center gap-2">
                <span>${esc(item.publisher)}</span>
                ${item.published_at ? `<span>· ${esc(item.published_at)}</span>` : ""}
              </div>
            </div>
          `;
        }).join("")
      : `<div class="text-xs text-slate-500 py-3">暂未抓取到近期催化新闻，可在下方手动记录下周重磅事件。</div>`;

    const savedMacroNote = localStorage.getItem(LS_MACRO_NOTE) || "";
    const savedCatalystNote = localStorage.getItem(LS_CATALYST_NOTE) || "";
    const savedConclusion = localStorage.getItem(LS_CONCLUSION) || "";
    const initialConclusion = savedConclusion || data.conclusion_draft || "";

    content.innerHTML = `
      ${renderOverviewBanner(data)}
      ${renderEtfAllocationCard(data)}
      <!-- 顶部 1 & 2 格：宏观锚 + 情绪温度计 -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <div class="p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-2.5">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-xs font-bold text-white">1. 宏观锚（10Y 美债 + DXY / 黄金 / 长债）</h3>
            <span class="px-2 py-0.5 rounded-full text-[11px] font-semibold border ${toneBadgeClass(m.tone)}">${esc(m.label || "--")}</span>
          </div>
          <div class="flex flex-wrap items-baseline gap-3">
            <span class="text-2xl font-bold text-white font-mono-num">${m.yield_pct != null ? m.yield_pct.toFixed(3) + "%" : "--"}</span>
            <span class="text-xs font-mono-num ${m.change_bps > 0 ? "text-rose-400" : "text-emerald-400"}">日 ${fmtBps(m.change_bps)}</span>
            <span class="text-[11px] font-mono-num text-slate-400">5D ${fmtBps(m.chg_5d_bps)} · 1M ${fmtBps(m.chg_1m_bps)}</span>
          </div>
          ${macroAuxHtml}
          <p class="text-[11px] text-slate-400 leading-relaxed">${esc(m.hint || "")}</p>
          ${(m.headlines && m.headlines.length) ? `
          <div class="p-2.5 rounded-xl bg-slate-900/75 border border-slate-800 space-y-1.5">
            <div class="flex items-center justify-between gap-2 text-[10px]">
              <span class="font-semibold text-cyan-300">本周宏观 / 美联储动态（自动抓取）</span>
              <span class="text-slate-500">${m.headlines.length} 条</span>
            </div>
            <div class="space-y-1 max-h-[96px] overflow-y-auto pr-1">
              ${m.headlines.map(h => {
                const tCls = h.macro_tone === "tight"
                  ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
                  : h.macro_tone === "easy"
                    ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                    : "bg-slate-800 text-slate-300 border-slate-700";
                const tLbl = h.macro_tone === "tight" ? "偏紧" : h.macro_tone === "easy" ? "偏松" : "中性";
                const tag0 = (h.zh_tags && h.zh_tags[0]) || "宏观";
                return `<div class="flex items-start gap-1.5 text-[11px] leading-snug">
                  <span class="shrink-0 px-1.5 py-0.2 rounded text-[9px] border ${tCls}">${esc(tag0)}·${tLbl}</span>
                  ${h.link ? `<a href="${esc(h.link)}" target="_blank" rel="noopener noreferrer" class="text-slate-200 hover:text-cyan-300 transition line-clamp-1">${esc(h.title)}</a>` : `<span class="text-slate-200 line-clamp-1">${esc(h.title)}</span>`}
                </div>`;
              }).join("")}
            </div>
          </div>` : ""}
          <div class="flex items-center gap-1.5">
            <input id="ckMacroNote" type="text" value="${esc(savedMacroNote || m.macro_note_auto || "")}"
                   placeholder="已自动抓取宏观焦点（也可手动补充/覆盖，自动保存）"
                   class="flex-1 px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700/80 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500" />
            ${m.macro_note_auto ? `<button id="btnResetMacroNote" type="button" class="shrink-0 px-2 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-[10px] transition cursor-pointer" title="恢复为自动抓取摘要">自动</button>` : ""}
          </div>
        </div>

        <div class="p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-2.5">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-xs font-bold text-white">2. 情绪温度计（VIX 恐慌指数）</h3>
            <span class="px-2 py-0.5 rounded-full text-[11px] font-semibold border ${toneBadgeClass(v.tone)}">${esc(v.label || "--")}</span>
          </div>
          <div class="flex flex-wrap items-baseline gap-3">
            <span class="text-2xl font-bold text-white font-mono-num">${v.vix != null ? v.vix.toFixed(2) : "--"}</span>
            <span class="text-xs font-mono-num ${v.change > 0 ? "text-rose-400" : "text-emerald-400"}">${fmtSigned(v.change)} (${fmtSigned(v.change_pct, "%")})</span>
            <span class="text-[11px] font-mono-num text-slate-400">20D均 ${v.ma20 != null ? v.ma20.toFixed(2) : "--"}</span>
          </div>
          <div class="flex items-center gap-1.5 text-[10px] font-mono-num pt-0.5">
            <span class="px-2 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/20">&lt;14 防追高</span>
            <span class="px-2 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/20">14–18 淡定</span>
            <span class="px-2 py-0.5 rounded bg-amber-500/10 text-amber-300 border border-amber-500/20">18–25 谨慎</span>
            <span class="px-2 py-0.5 rounded bg-rose-500/10 text-rose-300 border border-rose-500/20">&gt;25 留意错杀</span>
          </div>
          <p class="text-[11px] text-slate-400 leading-relaxed">${esc(v.hint || "")}</p>
        </div>
      </div>

      <!-- 第 3 格：趋势与关键位 -->
      <div class="p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-3">
        <div class="flex items-center justify-between gap-2">
          <h3 class="text-xs font-bold text-white">3. 趋势与关键位（QQQ / SPY 回撤档位与日线 FVG）</h3>
          <span class="text-[11px] text-slate-500 font-mono-num">数据日期 ${esc(qqq.as_of || spy.as_of || "--")}</span>
        </div>
        <div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
          ${renderIndexBlock(qqq, { ref: data.qqqm_ref, sync: data.tech_sync })}
          ${renderIndexBlock(spy, { ref: data.spym_ref, sync: data.cyclical_sync })}
        </div>
      </div>

      <!-- 第 4 & 5 格：板块强弱 + 近期催化 -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
        <div class="lg:col-span-6 p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <h3 class="text-xs font-bold text-white">4. 板块强弱</h3>
              <div class="flex items-center bg-slate-900 border border-slate-700/80 rounded-lg p-0.5 text-[10px]">
                <button type="button" id="btnSecMode1d" class="px-2 py-0.5 rounded-md font-semibold transition cursor-pointer ${sectorMode === "1d" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-white"}">今日</button>
                <button type="button" id="btnSecMode5d" class="px-2 py-0.5 rounded-md font-semibold transition cursor-pointer ${sectorMode === "5d" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-white"}">近5日</button>
              </div>
            </div>
            <span id="ckSectorSummary" class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">${esc(secView.summary)}</span>
          </div>
          <div id="ckSectorBars" class="space-y-1.5">${secView.html}</div>
        </div>

        <div class="lg:col-span-6 p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-2.5 flex flex-col">
          <h3 class="text-xs font-bold text-white">5. 下周 / 近期催化（财报、政策、出口管制/关税）</h3>
          ${catSummaryCardHtml}
          <div class="space-y-2 max-h-[210px] overflow-y-auto pr-1">${newsHtml}</div>
          <textarea id="ckCatalystNote" rows="2"
                    placeholder="手动记录你关注的财报、政策、出口管制或关税节点（自动保存）"
                    class="w-full px-3 py-2 rounded-lg bg-slate-900 border border-slate-700/80 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500">${esc(savedCatalystNote)}</textarea>
        </div>
      </div>

      <!-- 一句话结论 -->
      <div class="p-4 rounded-2xl bg-gradient-to-r from-cyan-950/60 via-slate-950 to-indigo-950/60 border border-cyan-500/35 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-xs sm:text-sm font-bold text-cyan-200">一句话结论（交易前只留这一句）</h3>
          <div class="flex flex-wrap items-center gap-2">
            <button id="btnResetConclusion" type="button" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] transition cursor-pointer">恢复自动草稿</button>
            <button id="btnSaveSnapshot" type="button" class="px-2.5 py-1 rounded-lg bg-emerald-600/85 hover:bg-emerald-500 text-white text-[11px] font-semibold transition cursor-pointer">保存本期记录</button>
            <button id="btnCopyCheckup" type="button" class="px-3 py-1 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] font-semibold transition cursor-pointer">一键复制体检表</button>
            <button id="btnCopyAiPrompt" type="button" class="px-3 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-[11px] font-semibold transition cursor-pointer" title="复制带完整数据与结构化分析指令的提示词，可直接粘贴给 AI">导出给AI分析</button>
          </div>
        </div>
        <textarea id="ckConclusion" rows="2"
                  class="w-full px-3 py-2 rounded-xl bg-slate-950/90 border border-cyan-500/30 text-sm font-medium text-white leading-relaxed focus:outline-none focus:border-cyan-400">${esc(initialConclusion)}</textarea>
        <p class="text-[10px] text-slate-400">模板：现在处于【什么环境】，主线是【什么板块】，我只等【哪个价位/信号】出手。修改后会自动保存在本地浏览器。</p>
        <details id="ckAiPromptDetails" class="mt-1 rounded-xl bg-slate-950/70 border border-indigo-500/25 px-3 py-2">
          <summary class="text-[11px] font-medium text-indigo-300 cursor-pointer select-none">预览 / 手动复制 AI 分析提示词（已含 QQQ/QQQM、SMH/XLK 与 5 格完整数据）</summary>
          <div class="mt-2">
            <textarea id="ckAiPromptPreview" readonly rows="10" class="w-full px-2.5 py-2 rounded-lg bg-slate-900 border border-slate-700/80 text-[11px] font-mono-num text-slate-200 leading-relaxed focus:outline-none focus:border-indigo-400"></textarea>
          </div>
        </details>
      </div>

      <!-- 历史体检记录 -->
      <details class="p-3.5 rounded-2xl bg-slate-950/80 border border-slate-800">
        <summary class="text-xs font-semibold text-slate-300 cursor-pointer select-none">历史体检记录（每周复盘）</summary>
        <div id="ckHistoryList" class="mt-2.5 space-y-2">${renderHistoryList()}</div>
      </details>
    `;

    // 绑定事件
    bindJumpButtons();
    bindHistoryButtons();

    const btn1d = document.getElementById("btnSecMode1d");
    const btn5d = document.getElementById("btnSecMode5d");
    const switchSectorMode = (mode) => {
      sectorMode = mode;
      const updated = renderSectorBars(sectors);
      const barsEl = document.getElementById("ckSectorBars");
      const sumEl = document.getElementById("ckSectorSummary");
      if (barsEl) barsEl.innerHTML = updated.html;
      if (sumEl) sumEl.textContent = updated.summary;
      if (btn1d) btn1d.className = `px-2 py-0.5 rounded-md font-semibold transition cursor-pointer ${mode === "1d" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-white"}`;
      if (btn5d) btn5d.className = `px-2 py-0.5 rounded-md font-semibold transition cursor-pointer ${mode === "5d" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-white"}`;
      bindJumpButtons();
    };
    if (btn1d) btn1d.addEventListener("click", () => switchSectorMode("1d"));
    if (btn5d) btn5d.addEventListener("click", () => switchSectorMode("5d"));

    const macroInput = document.getElementById("ckMacroNote");
    const catInput = document.getElementById("ckCatalystNote");
    const conclusionInput = document.getElementById("ckConclusion");
    const btnResetConcl = document.getElementById("btnResetConclusion");
    const btnSaveSnap = document.getElementById("btnSaveSnapshot");
    const btnCopy = document.getElementById("btnCopyCheckup");
    const btnCopyAi = document.getElementById("btnCopyAiPrompt");
    const aiDetails = document.getElementById("ckAiPromptDetails");
    const aiPreview = document.getElementById("ckAiPromptPreview");

    if (macroInput) {
      macroInput.addEventListener("input", () => localStorage.setItem(LS_MACRO_NOTE, macroInput.value));
    }
    const btnResetMacro = document.getElementById("btnResetMacroNote");
    if (btnResetMacro && macroInput) {
      btnResetMacro.addEventListener("click", () => {
        const autoTxt = m.macro_note_auto || "";
        macroInput.value = autoTxt;
        localStorage.removeItem(LS_MACRO_NOTE);
      });
    }
    if (catInput) {
      catInput.addEventListener("input", () => localStorage.setItem(LS_CATALYST_NOTE, catInput.value));
    }
    const btnApplyCat = document.getElementById("btnApplyCatSummary");
    if (btnApplyCat && catInput) {
      btnApplyCat.addEventListener("click", () => {
        const text = (lastData?.catalysts_summary?.headline_summary || "").trim();
        if (!text) return;
        catInput.value = text;
        localStorage.setItem(LS_CATALYST_NOTE, text);
        const orig = btnApplyCat.textContent;
        btnApplyCat.textContent = "已填入";
        setTimeout(() => { btnApplyCat.textContent = orig; }, 1400);
      });
    }
    if (conclusionInput) {
      conclusionInput.addEventListener("input", () => localStorage.setItem(LS_CONCLUSION, conclusionInput.value));
    }
    if (btnResetConcl && conclusionInput) {
      btnResetConcl.addEventListener("click", () => {
        const draft = lastData?.conclusion_draft || "";
        conclusionInput.value = draft;
        localStorage.removeItem(LS_CONCLUSION);
      });
    }
    if (btnSaveSnap) {
      btnSaveSnap.addEventListener("click", () => {
        const list = loadHistory();
        list.unshift({
          saved_at: new Date().toLocaleString("zh-CN", { hour12: false }).slice(0, 16),
          tnx: m.yield_pct != null ? `${m.yield_pct.toFixed(2)}%` : "--",
          vix: v.vix != null ? v.vix.toFixed(2) : "--",
          qqq_dd: qqq.drawdown_pct != null ? fmtSigned(qqq.drawdown_pct, "%") : "--",
          conclusion: (conclusionInput?.value || data.conclusion_draft || "").trim(),
          macro_note: (macroInput?.value || "").trim(),
          cat_note: (catInput?.value || "").trim(),
        });
        saveHistory(list);
        const histBox = document.getElementById("ckHistoryList");
        if (histBox) {
          histBox.innerHTML = renderHistoryList();
          bindHistoryButtons();
        }
        const orig = btnSaveSnap.textContent;
        btnSaveSnap.textContent = "已保存";
        setTimeout(() => { btnSaveSnap.textContent = orig; }, 1400);
      });
    }
    if (btnCopy) {
      btnCopy.addEventListener("click", async () => {
        const md = buildMarkdownSnapshot(data);
        try {
          await navigator.clipboard.writeText(md);
          const orig = btnCopy.textContent;
          btnCopy.textContent = "已复制";
          setTimeout(() => { btnCopy.textContent = orig; }, 1600);
        } catch (_) {
          window.prompt("复制以下 Markdown 体检表：", md);
        }
      });
    }
    const refreshAiPreview = () => {
      if (aiPreview) aiPreview.value = buildAiExportPrompt(data);
    };
    if (aiDetails) {
      aiDetails.addEventListener("toggle", () => {
        if (aiDetails.open) refreshAiPreview();
      });
    }
    if (btnCopyAi) {
      btnCopyAi.addEventListener("click", async () => {
        const orig = btnCopyAi.textContent;
        let promptText = "";
        try {
          promptText = buildAiExportPrompt(data);
        } catch (err) {
          const msg = `生成提示词失败：${err && err.message ? err.message : err}`;
          if (aiDetails) aiDetails.open = true;
          if (aiPreview) aiPreview.value = msg;
          btnCopyAi.textContent = "生成失败";
          setTimeout(() => { btnCopyAi.textContent = orig; }, 2200);
          return;
        }
        if (aiPreview) aiPreview.value = promptText;
        if (aiDetails) {
          aiDetails.open = true;
          aiDetails.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }

        let copied = false;
        // 1) 优先现代 Clipboard API
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          try {
            await navigator.clipboard.writeText(promptText);
            copied = true;
          } catch (_) {
            copied = false;
          }
        }
        // 2) 兼容 HTTP / Safari：execCommand("copy")
        if (!copied) {
          try {
            const ta = document.createElement("textarea");
            ta.value = promptText;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.left = "-9999px";
            document.body.appendChild(ta);
            ta.select();
            copied = document.execCommand("copy");
            document.body.removeChild(ta);
          } catch (_) {
            copied = false;
          }
        }

        if (copied) {
          btnCopyAi.textContent = "已复制 AI 提示词 ✓";
          setTimeout(() => { btnCopyAi.textContent = orig; }, 2000);
        } else {
          if (aiPreview) {
            aiPreview.focus();
            aiPreview.select();
          }
          btnCopyAi.textContent = "已展开，请 Cmd+C 复制";
          setTimeout(() => { btnCopyAi.textContent = orig; }, 2500);
        }
      });
    }
  }

  async function loadCheckup(forceRefresh = false) {
    if (spinner) spinner.classList.remove("hidden");
    if (badge) {
      badge.textContent = "拉取中...";
      badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-cyan-500/15 text-cyan-300 border border-cyan-500/30";
    }
    try {
      const resp = await fetch(`/api/market_checkup${forceRefresh ? "?refresh=1" : ""}`);
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        throw new Error(data.error || "接口返回异常");
      }
      render(data);
      hasLoadedOnce = true;
      if (badge) {
        badge.textContent = data.cached ? "已缓存" : "已更新";
        badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
      }
      if (meta) {
        meta.textContent = `更新时间 ${data.generated_at} · 5 分钟过完 5 格，不瞎猜涨跌，只写一句结论`;
      }
    } catch (err) {
      content.innerHTML = `<div class="py-12 text-center text-xs text-rose-400">加载市场体检表失败：${esc(err.message || err)}</div>`;
      if (badge) {
        badge.textContent = "加载失败";
        badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30";
      }
    } finally {
      if (spinner) spinner.classList.add("hidden");
    }
  }

  btnOpen.addEventListener("click", () => {
    modal.classList.remove("hidden");
    if (!hasLoadedOnce) loadCheckup(false);
  });

  if (btnClose) {
    btnClose.addEventListener("click", () => modal.classList.add("hidden"));
  }
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.add("hidden");
  });
  if (btnRefresh) {
    btnRefresh.addEventListener("click", () => loadCheckup(true));
  }
})();
