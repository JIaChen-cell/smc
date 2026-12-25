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

  let lastData = null;
  let hasLoadedOnce = false;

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

  function renderIndexBlock(idx) {
    if (!idx || !idx.ok) {
      return `<div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800 text-xs text-slate-500">暂未获取到数据</div>`;
    }
    const chgCls = idx.change_pct >= 0 ? "text-emerald-400" : "text-rose-400";
    const ddCls = idx.drawdown_pct <= -10 ? "text-rose-400" : idx.drawdown_pct <= -5 ? "text-amber-300" : "text-emerald-300";

    const bullHtml = (idx.fvg_bullish && idx.fvg_bullish.length)
      ? idx.fvg_bullish.map(z => `<span class="inline-block px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/25 text-emerald-300 font-mono-num text-[11px]">支撑 $${z.low.toFixed(2)}–$${z.high.toFixed(2)} (${fmtSigned(z.dist_pct, "%")})</span>`).join(" ")
      : `<span class="text-slate-500 text-[11px]">近期无明显未回补看涨 FVG</span>`;

    const bearHtml = (idx.fvg_bearish && idx.fvg_bearish.length)
      ? idx.fvg_bearish.map(z => `<span class="inline-block px-2 py-0.5 rounded bg-rose-500/10 border border-rose-500/25 text-rose-300 font-mono-num text-[11px]">阻力 $${z.low.toFixed(2)}–$${z.high.toFixed(2)} (${fmtSigned(z.dist_pct, "%")})</span>`).join(" ")
      : `<span class="text-slate-500 text-[11px]">近期无明显未回补看跌 FVG</span>`;

    return `
      <div class="p-3 rounded-xl bg-slate-900/85 border border-slate-800 space-y-2">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-baseline gap-2">
            <span class="text-sm font-bold text-white font-mono-num">${esc(idx.symbol)}</span>
            <span class="text-sm font-semibold text-slate-200 font-mono-num">$${idx.price.toFixed(2)}</span>
            <span class="text-xs font-semibold font-mono-num ${chgCls}">${fmtSigned(idx.change_pct, "%")}</span>
          </div>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-300 border border-slate-700">${esc(idx.trend)}</span>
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
      </div>
    `;
  }

  function buildMarkdownSnapshot(data) {
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const s = data.sectors || {};
    const leaders = (s.leaders || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、");
    const laggards = (s.laggards || []).map(r => `${r.name}(${r.symbol} ${fmtSigned(r.chg_1d, "%")})`).join("、");
    const macroNote = (document.getElementById("ckMacroNote")?.value || "").trim();
    const catNote = (document.getElementById("ckCatalystNote")?.value || "").trim();
    const conclusion = (document.getElementById("ckConclusion")?.value || data.conclusion_draft || "").trim();

    return [
      `# 市场体检表（${data.generated_at || ""}）`,
      `1. **宏观锚**：10Y 美债 ${m.yield_pct != null ? m.yield_pct.toFixed(3) + "%" : "--"}（${fmtBps(m.change_bps)}，${m.label || ""}）${macroNote ? " | 备注：" + macroNote : ""}`,
      `2. **情绪温度计**：VIX ${v.vix != null ? v.vix.toFixed(2) : "--"}（${fmtSigned(v.change)}，20D均 ${v.ma20 != null ? v.ma20.toFixed(2) : "--"}，${v.label || ""}）`,
      `3. **趋势与关键位**：QQQ $${qqq.price ?? "--"}（距高点 ${fmtSigned(qqq.drawdown_pct, "%")}，20D $${qqq.swing_low_20d ?? "--"}–$${qqq.swing_high_20d ?? "--"}） | SPY $${spy.price ?? "--"}（距高点 ${fmtSigned(spy.drawdown_pct, "%")}，20D $${spy.swing_low_20d ?? "--"}–$${spy.swing_high_20d ?? "--"}）`,
      `4. **板块强弱**：${s.style_summary || ""} | 领涨：${leaders || "--"} | 拖后腿：${laggards || "--"}`,
      `5. **近期催化**：${catNote || (data.catalysts_summary && data.catalysts_summary.headline_summary) || (data.catalysts || []).slice(0, 2).map(n => n.title).join("；") || "无"}`,
      ``,
      `> **一句话结论**：${conclusion}`,
    ].join("\n");
  }

  function render(data) {
    lastData = data;
    const m = data.macro || {};
    const v = data.vix || {};
    const qqq = (data.indices || {}).QQQ || {};
    const spy = (data.indices || {}).SPY || {};
    const sectors = data.sectors || {};
    const rows = sectors.rows || [];
    const catalysts = data.catalysts || [];

    const maxAbs = Math.max(1.0, ...rows.map(r => Math.abs(r.chg_1d || 0)));
    const sectorBarsHtml = rows.length
      ? rows.map(r => {
          const pos = r.chg_1d >= 0;
          const widthPct = Math.min(100, Math.round((Math.abs(r.chg_1d) / maxAbs) * 100));
          const barCls = pos ? "bg-emerald-500/80" : "bg-rose-500/80";
          const txtCls = pos ? "text-emerald-400" : "text-rose-400";
          return `
            <div class="grid grid-cols-12 items-center gap-2 text-[11px]">
              <div class="col-span-4 sm:col-span-3 truncate">
                <span class="font-bold text-slate-200 font-mono-num">${esc(r.symbol)}</span>
                <span class="text-slate-400 ml-1">${esc(r.name)}</span>
              </div>
              <div class="col-span-5 sm:col-span-6 h-2.5 rounded-full bg-slate-800/90 overflow-hidden">
                <div class="h-full rounded-full ${barCls}" style="width:${widthPct}%"></div>
              </div>
              <div class="col-span-3 text-right font-mono-num font-semibold ${txtCls}">
                ${fmtSigned(r.chg_1d, "%")}
                <span class="text-[10px] text-slate-500 font-normal ml-1 hidden sm:inline">5D ${fmtSigned(r.chg_5d, "%")}</span>
              </div>
            </div>
          `;
        }).join("")
      : `<div class="text-xs text-slate-500 py-4 text-center">暂未获取到板块 ETF 数据</div>`;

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
          </div>
          ${catSummary.total_count ? `<button id="btnApplyCatSummary" type="button" class="px-2 py-0.5 rounded-lg bg-cyan-600/80 hover:bg-cyan-500 text-white text-[10px] font-medium transition cursor-pointer">一键填入备注</button>` : ""}
        </div>
        <p class="text-[11px] text-slate-200 leading-relaxed">${esc(catSummary.headline_summary || "暂未生成新闻总结。")}</p>
        ${catTopicsHtml ? `<div class="flex flex-wrap gap-1.5">${catTopicsHtml}</div>` : ""}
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
      <!-- 顶部 1 & 2 格：宏观锚 + 情绪温度计 -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <div class="p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-2.5">
          <div class="flex items-center justify-between gap-2">
            <h3 class="text-xs font-bold text-white">1. 宏观锚（10Y 美债收益率）</h3>
            <span class="px-2 py-0.5 rounded-full text-[11px] font-semibold border ${toneBadgeClass(m.tone)}">${esc(m.label || "--")}</span>
          </div>
          <div class="flex flex-wrap items-baseline gap-3">
            <span class="text-2xl font-bold text-white font-mono-num">${m.yield_pct != null ? m.yield_pct.toFixed(3) + "%" : "--"}</span>
            <span class="text-xs font-mono-num ${m.change_bps > 0 ? "text-rose-400" : "text-emerald-400"}">日 ${fmtBps(m.change_bps)}</span>
            <span class="text-[11px] font-mono-num text-slate-400">5D ${fmtBps(m.chg_5d_bps)} · 1M ${fmtBps(m.chg_1m_bps)}</span>
          </div>
          <p class="text-[11px] text-slate-400 leading-relaxed">${esc(m.hint || "")}</p>
          <input id="ckMacroNote" type="text" value="${esc(savedMacroNote)}"
                 placeholder="手动补充本周重磅数据 / 美联储官员表态（自动保存）"
                 class="w-full px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-700/80 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-cyan-500" />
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
          <h3 class="text-xs font-bold text-white">3. 趋势与关键位（QQQ / SPY 回撤与未回补日线 FVG）</h3>
          <span class="text-[11px] text-slate-500 font-mono-num">数据日期 ${esc(qqq.as_of || spy.as_of || "--")}</span>
        </div>
        <div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
          ${renderIndexBlock(qqq)}
          ${renderIndexBlock(spy)}
        </div>
      </div>

      <!-- 第 4 & 5 格：板块强弱 + 近期催化 -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
        <div class="lg:col-span-6 p-4 rounded-2xl bg-slate-950/90 border border-slate-800 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-xs font-bold text-white">4. 板块强弱（今日领涨 vs 拖后腿）</h3>
            <span class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">${esc(sectors.style_summary || "--")}</span>
          </div>
          <div class="space-y-2">${sectorBarsHtml}</div>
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
          <div class="flex items-center gap-2">
            <button id="btnResetConclusion" type="button" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-[11px] transition cursor-pointer">恢复自动草稿</button>
            <button id="btnCopyCheckup" type="button" class="px-3 py-1 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] font-semibold transition cursor-pointer">一键复制体检表</button>
          </div>
        </div>
        <textarea id="ckConclusion" rows="2"
                  class="w-full px-3 py-2 rounded-xl bg-slate-950/90 border border-cyan-500/30 text-sm font-medium text-white leading-relaxed focus:outline-none focus:border-cyan-400">${esc(initialConclusion)}</textarea>
        <p class="text-[10px] text-slate-400">模板：现在处于【什么环境】，主线是【什么板块】，我只等【哪个价位/信号】出手。修改后会自动保存在本地浏览器。</p>
      </div>
    `;

    const macroInput = document.getElementById("ckMacroNote");
    const catInput = document.getElementById("ckCatalystNote");
    const conclusionInput = document.getElementById("ckConclusion");
    const btnResetConcl = document.getElementById("btnResetConclusion");
    const btnCopy = document.getElementById("btnCopyCheckup");

    if (macroInput) {
      macroInput.addEventListener("input", () => localStorage.setItem(LS_MACRO_NOTE, macroInput.value));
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
