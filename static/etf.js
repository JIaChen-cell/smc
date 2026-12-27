(() => {
  const modal = document.getElementById("dcaModal");
  const tabBtnDca = document.getElementById("tabBtnDcaMain");
  const tabBtnEtf = document.getElementById("tabBtnEtfZones");
  const panelDca = document.getElementById("dcaTabPanel");
  const panelEtf = document.getElementById("etfTabPanel");
  const btnRefresh = document.getElementById("btnRefreshEtf");
  const spinner = document.getElementById("etfSpinner");
  const body = document.getElementById("etfContent");
  const badge = document.getElementById("etfBadge");
  const meta = document.getElementById("etfMeta");
  let loadedOnce = false;

  if (!modal || !tabBtnEtf || !panelEtf || !body) return;

  function setTab(tab) {
    const isEtf = tab === "etf";
    if (panelDca) panelDca.classList.toggle("hidden", isEtf);
    panelEtf.classList.toggle("hidden", !isEtf);
    if (tabBtnDca) {
      tabBtnDca.className = isEtf
        ? "px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 hover:text-white font-medium transition cursor-pointer"
        : "px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold transition cursor-pointer";
    }
    tabBtnEtf.className = isEtf
      ? "px-3 py-1.5 rounded-lg bg-emerald-600 text-white font-semibold transition cursor-pointer"
      : "px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 hover:text-white font-medium transition cursor-pointer";
    if (isEtf && !loadedOnce) {
      loadedOnce = true;
      loadEtfZones();
    }
  }

  const COLOR_MAP = {
    sky: "bg-sky-500/15 text-sky-300 border-sky-500/35",
    emerald: "bg-emerald-500/15 text-emerald-300 border-emerald-500/35",
    amber: "bg-amber-500/15 text-amber-300 border-amber-500/35",
    rose: "bg-rose-500/15 text-rose-300 border-rose-500/35",
  };

  const escapeHtml = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function jumpToChart(symbol) {
    modal.classList.add("hidden");
    const symInput = document.getElementById("inputSymbol");
    if (symInput) symInput.value = symbol;
    const dailyBtn = document.querySelector('.tf-btn[data-tf="1d"]');
    if (dailyBtn) dailyBtn.click();
    const analyzeBtn = document.getElementById("btnAnalyze");
    if (analyzeBtn && !dailyBtn) analyzeBtn.click();
  }

  function renderCard(item) {
    if (!item.ok) {
      return `
        <div class="bg-slate-950/70 border border-rose-500/30 rounded-2xl p-4 text-xs text-rose-300">
          <div class="font-bold text-sm mb-1">${escapeHtml(item.symbol)} 加载失败</div>
          <div class="text-slate-400">${escapeHtml(item.error || "未知错误")}</div>
        </div>
      `;
    }

    const z = item.current_zone || {};
    const zClass = COLOR_MAP[z.color] || COLOR_MAP.sky;
    const chgClass = item.change_pct >= 0 ? "text-emerald-400" : "text-rose-400";
    const chgSign = item.change_pct >= 0 ? "+" : "";
    const trendBadge =
      item.trend === "BULLISH"
        ? '<span class="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 text-[10px] font-semibold">日线多头</span>'
        : item.trend === "BEARISH"
        ? '<span class="px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30 text-[10px] font-semibold">日线空头</span>'
        : '<span class="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[10px] font-semibold">日线震荡</span>';

    const tiersHtml = (item.tiers || [])
      .map((t) => {
        const activeCls = t.active
          ? "bg-emerald-500/10 border-emerald-500/40"
          : "bg-slate-900/60 border-slate-800/80";
        const tag = t.active
          ? '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] bg-emerald-500/25 text-emerald-200 font-semibold">当前所处</span>'
          : "";
        return `
          <div class="border ${activeCls} rounded-xl px-3 py-2 flex items-center justify-between gap-2 text-xs">
            <div class="min-w-0">
              <div class="font-semibold text-slate-200 flex items-center flex-wrap">
                <span>${escapeHtml(t.name)}</span>${tag}
              </div>
              <div class="text-[11px] text-slate-400 mt-0.5">${escapeHtml(t.drawdown_range)} · ${escapeHtml(t.note)}</div>
            </div>
            <div class="text-right shrink-0 font-mono-num">
              <div class="text-slate-100 font-semibold">$${t.price_low.toFixed(2)} - $${t.price_high.toFixed(2)}</div>
              <div class="text-[11px] text-sky-300 font-bold">建议权重 ${escapeHtml(t.multiplier)}</div>
            </div>
          </div>
        `;
      })
      .join("");

    const supportsHtml = (item.support_zones || []).length
      ? item.support_zones
          .map(
            (s) => `
            <span class="px-2 py-1 rounded-lg bg-slate-900 border border-slate-700/80 text-[11px] font-mono-num text-emerald-300">
              ${escapeHtml(s.kind)} #${s.id}: $${s.low.toFixed(2)}-$${s.high.toFixed(2)}
            </span>`
          )
          .join("")
      : '<span class="text-[11px] text-slate-500">当前下方暂无未回补的日线看涨 FVG/iFVG</span>';

    const resistancesHtml = (item.resistance_zones || []).length
      ? item.resistance_zones
          .map(
            (r) => `
            <span class="px-2 py-1 rounded-lg bg-slate-900 border border-slate-700/80 text-[11px] font-mono-num text-rose-300">
              ${escapeHtml(r.kind)} #${r.id}: $${r.low.toFixed(2)}-$${r.high.toFixed(2)}
            </span>`
          )
          .join("")
      : '<span class="text-[11px] text-slate-500">当前上方暂无未回补的日线看跌 FVG/iFVG</span>';

    const trimsHtml = (item.trim_zones || [])
      .map((t) => {
        const activeCls = t.active
          ? "bg-amber-500/10 border-amber-500/45"
          : "bg-slate-900/60 border-slate-800/80";
        const tag = t.active
          ? '<span class="ml-1.5 px-1.5 py-0.5 rounded text-[10px] bg-amber-500/25 text-amber-200 font-semibold">触及关注</span>'
          : "";
        return `
          <div class="border ${activeCls} rounded-xl px-3 py-2 flex items-center justify-between gap-2 text-xs">
            <div class="min-w-0">
              <div class="font-semibold text-slate-200 flex items-center flex-wrap">
                <span>${escapeHtml(t.name)}</span>${tag}
              </div>
              <div class="text-[11px] text-slate-400 mt-0.5">${escapeHtml(t.note)}</div>
            </div>
            <div class="text-right shrink-0 font-mono-num">
              <div class="text-slate-100 font-semibold">$${t.price_low.toFixed(2)} - $${t.price_high.toFixed(2)}</div>
              <div class="text-[11px] text-amber-300 font-bold">${escapeHtml(t.ratio)}</div>
            </div>
          </div>
        `;
      })
      .join("");

    const overheatBadge = item.is_overheated
      ? '<span class="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-500/35 text-[10px] font-semibold">短线偏热预警</span>'
      : "";

    return `
      <div class="bg-slate-950/70 border border-slate-800 rounded-2xl p-4 flex flex-col gap-3">
        <div class="flex items-start justify-between gap-3">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <h3 class="text-base font-bold text-white font-mono-num">${escapeHtml(item.symbol)}</h3>
              ${trendBadge}
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-semibold ${zClass}">
                ${escapeHtml(z.label)} (${escapeHtml(z.multiplier)})
              </span>
              ${overheatBadge}
            </div>
            <div class="mt-1.5 flex items-baseline gap-2.5 font-mono-num">
              <span class="text-2xl font-bold text-white">$${item.price.toFixed(2)}</span>
              <span class="text-xs font-semibold ${chgClass}">${chgSign}${item.change_pct.toFixed(2)}%</span>
              <span class="text-[11px] text-slate-400">距52周高点 <b class="text-amber-300">${item.drawdown_pct.toFixed(2)}%</b></span>
            </div>
          </div>
          <button data-jump-etf="${escapeHtml(item.symbol)}"
                  class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs text-slate-200 transition cursor-pointer shrink-0">
            看日线 K 线
          </button>
        </div>

        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-mono-num">
          <div class="bg-slate-900/80 border border-slate-800 rounded-xl px-2.5 py-2">
            <div class="text-[10px] text-slate-400">52W 高 / 低</div>
            <div class="text-slate-100 font-semibold mt-0.5">$${item.high_52w.toFixed(2)} / $${item.low_52w.toFixed(2)}</div>
          </div>
          <div class="bg-slate-900/80 border border-slate-800 rounded-xl px-2.5 py-2">
            <div class="text-[10px] text-slate-400">RSI(14)</div>
            <div class="font-semibold mt-0.5 ${item.rsi14 <= 38 ? "text-emerald-400" : item.rsi14 >= 68 ? "text-rose-400" : "text-slate-100"}">${item.rsi14.toFixed(1)}</div>
          </div>
          <div class="bg-slate-900/80 border border-slate-800 rounded-xl px-2.5 py-2">
            <div class="text-[10px] text-slate-400">MA50 (偏离)</div>
            <div class="text-slate-100 font-semibold mt-0.5">$${item.ma.ma50.toFixed(2)} <span class="text-[10px] text-slate-400">(${item.ma_diff_pct.ma50 >= 0 ? "+" : ""}${item.ma_diff_pct.ma50}%)</span></div>
          </div>
          <div class="bg-slate-900/80 border border-slate-800 rounded-xl px-2.5 py-2">
            <div class="text-[10px] text-slate-400">MA200 (偏离)</div>
            <div class="text-slate-100 font-semibold mt-0.5">$${item.ma.ma200.toFixed(2)} <span class="text-[10px] text-slate-400">(${item.ma_diff_pct.ma200 >= 0 ? "+" : ""}${item.ma_diff_pct.ma200}%)</span></div>
          </div>
        </div>

        <div class="text-xs text-slate-300 bg-slate-900/60 border border-slate-800/80 rounded-xl px-3 py-2">
          ${escapeHtml(z.summary)}
        </div>

        <div class="space-y-1.5">
          <div class="text-[11px] font-semibold text-slate-400">四档回撤定投 / 波段买入参考区间（锚定52周高点）</div>
          ${tiersHtml}
        </div>

        <div class="space-y-1.5 pt-1 border-t border-slate-800/80">
          <div class="flex items-center justify-between gap-2 text-[11px]">
            <span class="font-semibold text-amber-300">三档波段减仓 / 止盈参考区</span>
            <span class="text-slate-500">仅针对回调加仓的波段筹码，长线底仓建议持有</span>
          </div>
          ${trimsHtml}
        </div>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          <div>
            <div class="text-[11px] font-semibold text-slate-400 mb-1.5">下方支撑（看涨 FVG / iFVG）</div>
            <div class="flex flex-wrap gap-1.5">${supportsHtml}</div>
          </div>
          <div>
            <div class="text-[11px] font-semibold text-slate-400 mb-1.5">上方阻力（看跌 FVG / iFVG）</div>
            <div class="flex flex-wrap gap-1.5">${resistancesHtml}</div>
          </div>
        </div>
      </div>
    `;
  }

  async function loadEtfZones() {
    spinner.classList.remove("hidden");
    btnRefresh.disabled = true;
    badge.textContent = "计算中...";
    body.innerHTML = '<div class="col-span-full text-center py-12 text-xs text-slate-400">正在拉取 QQQM / SPY 日线行情并计算回撤档位与 SMC 支撑...</div>';
    try {
      const resp = await fetch("/api/etf_zones?symbols=QQQM,SPY");
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || "接口返回异常");
      body.innerHTML = (data.items || []).map(renderCard).join("");
      body.querySelectorAll("[data-jump-etf]").forEach((btn) => {
        btn.addEventListener("click", () => jumpToChart(btn.dataset.jumpEtf));
      });
      badge.textContent = "已更新";
      if (meta) meta.textContent = `数据更新时间：${data.updated_at} · 周期：1Y 日线`;
    } catch (err) {
      badge.textContent = "加载失败";
      body.innerHTML = `<div class="col-span-full text-center py-12 text-xs text-rose-400">加载失败：${escapeHtml(err.message)}</div>`;
    } finally {
      spinner.classList.add("hidden");
      btnRefresh.disabled = false;
    }
  }

  if (tabBtnDca) tabBtnDca.addEventListener("click", () => setTab("dca"));
  tabBtnEtf.addEventListener("click", () => setTab("etf"));
  const btnOpenMerged = document.getElementById("btnOpenDca");
  if (btnOpenMerged) {
    btnOpenMerged.addEventListener("click", () => setTab("dca"));
  }
  if (btnRefresh) btnRefresh.addEventListener("click", () => {
    loadedOnce = true;
    loadEtfZones();
  });
})();
