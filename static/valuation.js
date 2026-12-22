(() => {
  const btnOpen = document.getElementById("btnOpenValuation");
  const btnClose = document.getElementById("btnCloseValuation");
  const modal = document.getElementById("valuationModal");
  const btnRun = document.getElementById("btnRunValuation");
  const spinner = document.getElementById("valSpinner");
  const badge = document.getElementById("valBadge");
  const metaEl = document.getElementById("valMeta");
  const contentEl = document.getElementById("valContent");
  const inputSym = document.getElementById("valSymbol");
  const inputWacc = document.getElementById("valWacc");
  const inputGrowth = document.getElementById("valGrowth");
  const inputTermG = document.getElementById("valTermG");

  if (!btnOpen || !modal) return;

  function fmtNum(v, digits = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return `${Number(v).toFixed(digits)}${suffix}`;
  }

  function fmtPrice(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return `$${Number(v).toFixed(2)}`;
  }

  function verdictStyle(level) {
    if (level === "undervalued") return "bg-emerald-500/20 text-emerald-300 border-emerald-500/40";
    if (level === "undervalued_mild") return "bg-teal-500/20 text-teal-300 border-teal-500/40";
    if (level === "overvalued") return "bg-rose-500/20 text-rose-300 border-rose-500/40";
    if (level === "overvalued_mild") return "bg-amber-500/20 text-amber-300 border-amber-500/40";
    return "bg-slate-800 text-slate-300 border-slate-700";
  }

  function renderValuation(data) {
    if (!data || !data.ok) {
      contentEl.innerHTML = `<div class="p-8 text-center text-xs text-rose-400">估值加载失败：${(data && data.error) || "未知错误"}</div>`;
      return;
    }

    const s = data.summary || {};
    const m = data.metrics || {};
    const a = data.assumptions || {};
    const price = Number(data.price || 0);

    // 同步默认/自动计算的参数到输入框（仅当用户未填或刚切换标的）
    if (inputWacc && inputWacc.dataset.touched !== "1" && a.wacc_pct != null) inputWacc.value = a.wacc_pct;
    if (inputGrowth && inputGrowth.dataset.touched !== "1" && a.growth_pct != null) inputGrowth.value = a.growth_pct;
    if (inputTermG && inputTermG.dataset.touched !== "1" && a.term_g_pct != null) inputTermG.value = a.term_g_pct;

    badge.textContent = s.verdict || "已完成";
    badge.className = `px-2 py-0.5 rounded-full text-[11px] font-semibold border ${verdictStyle(s.verdict_level)}`;
    metaEl.textContent = `${data.name || data.symbol} · ${data.sector || ""} / ${data.industry || ""} · 市值 ${data.market_cap_b != null ? `$${data.market_cap_b}B` : "--"} · 更新于 ${data.updated_at || "--"}`;

    const upside = s.upside_pct;
    const upsideStr = upside == null ? "--" : `${upside >= 0 ? "+" : ""}${upside.toFixed(1)}%`;
    const upsideCls = upside == null ? "text-slate-300" : (upside >= 0 ? "text-emerald-400" : "text-rose-400");

    // Football Field 比例尺计算
    const availModels = (data.models || []).filter(x => x.available && x.mid != null);
    let minVal = price;
    let maxVal = price;
    availModels.forEach(x => {
      minVal = Math.min(minVal, x.low, x.mid);
      maxVal = Math.max(maxVal, x.high, x.mid);
    });
    const spanPad = Math.max((maxVal - minVal) * 0.12, price * 0.08, 1);
    const axisMin = Math.max(0, minVal - spanPad);
    const axisMax = maxVal + spanPad;
    const toPct = (v) => Math.max(0, Math.min(100, ((v - axisMin) / Math.max(axisMax - axisMin, 1e-6)) * 100));
    const pricePct = toPct(price);

    const footballRows = (data.models || []).map(x => {
      if (!x.available) {
        return `
          <div class="grid grid-cols-12 items-center gap-3 py-2.5 border-b border-slate-800/70 text-xs">
            <div class="col-span-4 text-slate-300 font-medium">${x.name}</div>
            <div class="col-span-8 text-slate-500 italic">${x.reason || "暂不可用"}</div>
          </div>`;
      }
      const left = toPct(x.low);
      const right = toPct(x.high);
      const mid = toPct(x.mid);
      const width = Math.max(1.5, right - left);
      return `
        <div class="grid grid-cols-12 items-center gap-3 py-2.5 border-b border-slate-800/70 text-xs">
          <div class="col-span-4">
            <div class="font-semibold text-slate-100">${x.name}</div>
            <div class="text-[10px] text-slate-400 mt-0.5 leading-snug">${x.note || ""}</div>
          </div>
          <div class="col-span-6">
            <div class="relative h-7 rounded-lg bg-slate-950 border border-slate-800/90 overflow-hidden">
              <div class="absolute top-1.5 bottom-1.5 rounded bg-gradient-to-r from-sky-600/50 via-indigo-500/70 to-emerald-500/55 border border-sky-400/50"
                   style="left:${left.toFixed(2)}%; width:${width.toFixed(2)}%;"></div>
              <div class="absolute top-0 bottom-0 w-0.5 bg-white shadow" style="left:${mid.toFixed(2)}%;" title="中性估值 ${fmtPrice(x.mid)}"></div>
              <div class="absolute top-0 bottom-0 w-0.5 bg-amber-400 z-10" style="left:${pricePct.toFixed(2)}%;" title="现价 ${fmtPrice(price)}"></div>
            </div>
            <div class="flex justify-between text-[10px] font-mono-num text-slate-400 mt-1">
              <span>${fmtPrice(x.low)}</span>
              <span class="text-white font-semibold">中枢 ${fmtPrice(x.mid)}</span>
              <span>${fmtPrice(x.high)}</span>
            </div>
          </div>
          <div class="col-span-2 text-right font-mono-num">
            ${(() => {
              const diff = ((x.mid - price) / price) * 100;
              const cls = diff >= 0 ? "text-emerald-400" : "text-rose-400";
              return `<span class="font-bold ${cls}">${diff >= 0 ? "+" : ""}${diff.toFixed(1)}%</span>`;
            })()}
          </div>
        </div>`;
    }).join("");

    // 敏感性矩阵 HTML
    let sensHtml = "";
    const sens = data.sensitivity;
    if (sens && sens.grid && sens.grid.length) {
      const headerCells = sens.tg_axis.map(tg => `<th class="py-1.5 px-2 text-center font-mono-num text-slate-400">${tg.toFixed(1)}%</th>`).join("");
      const bodyRows = sens.grid.map((row, rIdx) => {
        const wLabel = sens.wacc_axis[rIdx].toFixed(2);
        const cells = row.map(v => {
          if (v == null) return `<td class="py-1.5 px-2 text-center text-slate-600">--</td>`;
          const diff = (v - price) / price;
          let bg = "bg-slate-900/70 text-slate-200";
          if (diff >= 0.15) bg = "bg-emerald-500/25 text-emerald-200";
          else if (diff >= 0.03) bg = "bg-emerald-500/12 text-emerald-300";
          else if (diff <= -0.15) bg = "bg-rose-500/25 text-rose-200";
          else if (diff <= -0.03) bg = "bg-rose-500/12 text-rose-300";
          const isCenter = (rIdx === 2 && row.indexOf(v) === 2) ? "ring-1 ring-sky-400 font-bold" : "";
          return `<td class="py-1.5 px-2 text-center font-mono-num rounded ${bg} ${isCenter}">$${v.toFixed(0)}</td>`;
        }).join("");
        return `<tr><th class="py-1.5 px-2 text-left font-mono-num text-slate-400 whitespace-nowrap">${wLabel}%</th>${cells}</tr>`;
      }).join("");
      sensHtml = `
        <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
          <div class="flex items-center justify-between gap-2 text-xs">
            <span class="font-semibold text-white">DCF 敏感性矩阵（WACC 纵轴 × 永续增速 g 横轴）</span>
            <span class="text-[10px] text-slate-400">绿色=高于现价 ${fmtPrice(price)} · 红色=低于现价</span>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full text-[11px] border-separate border-spacing-1">
              <thead>
                <tr>
                  <th class="py-1 px-2 text-left text-slate-500">WACC \\ g</th>
                  ${headerCells}
                </tr>
              </thead>
              <tbody>${bodyRows}</tbody>
            </table>
          </div>
        </div>`;
    }

    // 质量排雷卡片
    const flagHtml = (data.red_flags || []).length
      ? data.red_flags.map(f => {
          const cls = f.level === "warn"
            ? "bg-amber-500/10 border-amber-500/30 text-amber-200"
            : "bg-emerald-500/10 border-emerald-500/30 text-emerald-200";
          const icon = f.level === "warn" ? "⚠️" : "✅";
          return `
            <div class="p-2.5 rounded-lg border ${cls} text-xs">
              <div class="font-semibold">${icon} ${f.title}</div>
              <div class="text-[11px] opacity-90 mt-0.5 leading-snug">${f.detail}</div>
            </div>`;
        }).join("")
      : `<div class="text-xs text-slate-500">暂无显著财务质量异常或数据不足。</div>`;

    // DSO 趋势小条
    let dsoHtml = "";
    if (data.dso && data.dso.available && (data.dso.history || []).length) {
      const chips = data.dso.history.map(p =>
        `<span class="px-2 py-1 rounded bg-slate-900 border border-slate-800 text-[10px] font-mono-num text-slate-300">${p.date}: <b class="text-white">${p.dso}天</b></span>`
      ).join("");
      dsoHtml = `
        <div class="mt-2.5 pt-2.5 border-t border-slate-800/80">
          <div class="text-[11px] text-slate-400 mb-1.5">应收账款周转天数 (DSO) 季度趋势：</div>
          <div class="flex flex-wrap gap-1.5">${chips}</div>
        </div>`;
    }

    contentEl.innerHTML = `
      <!-- KPI 汇总 -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
        <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800">
          <div class="text-slate-400">当前股价</div>
          <div class="text-lg font-bold text-amber-300 font-mono-num mt-1">${fmtPrice(price)}</div>
          <div class="text-[10px] text-slate-500 font-mono-num mt-0.5">Beta ${fmtNum(a.beta, 2)}</div>
        </div>
        <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800">
          <div class="text-slate-400">多模型公允中枢</div>
          <div class="text-lg font-bold text-white font-mono-num mt-1">${fmtPrice(s.fair_mid)}</div>
          <div class="text-[10px] text-slate-500 font-mono-num mt-0.5">基于 ${s.models_used || 0} 个有效模型</div>
        </div>
        <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800">
          <div class="text-slate-400">隐含涨跌空间</div>
          <div class="text-lg font-bold ${upsideCls} font-mono-num mt-1">${upsideStr}</div>
          <div class="text-[10px] text-slate-500 font-mono-num mt-0.5">${s.verdict || "--"}</div>
        </div>
        <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800">
          <div class="text-slate-400">估值全范围 (Low–High)</div>
          <div class="text-sm font-bold text-sky-300 font-mono-num mt-1.5">${fmtPrice(s.fair_low)} – ${fmtPrice(s.fair_high)}</div>
          <div class="text-[10px] text-slate-500 mt-0.5">交叉验证参考区间</div>
        </div>
      </div>

      <!-- Football Field 区间图 -->
      <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800">
        <div class="flex flex-wrap items-center justify-between gap-2 pb-2 mb-1 border-b border-slate-800/80 text-xs">
          <span class="font-semibold text-white">Football Field · 华尔街多模型估值对比</span>
          <span class="text-[10px] text-amber-300 font-mono-num">竖黄线 = 现价 ${fmtPrice(price)} · 竖白线 = 模型中性值</span>
        </div>
        ${footballRows}
      </div>

      <!-- 核心倍数与 DCF 敏感性矩阵 -->
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-3">
        <div class="lg:col-span-5 p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2 text-xs">
          <div class="font-semibold text-white">核心估值与财务指标</div>
          <div class="grid grid-cols-2 gap-2 font-mono-num">
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">Forward P/E</div><div class="font-bold text-white mt-0.5">${fmtNum(m.forward_pe, 2, "x")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">Trailing P/E</div><div class="font-bold text-white mt-0.5">${fmtNum(m.trailing_pe, 2, "x")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">EV / EBITDA</div><div class="font-bold text-white mt-0.5">${fmtNum(m.ev_ebitda, 2, "x")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">PEG 指标</div><div class="font-bold text-cyan-300 mt-0.5">${fmtNum(m.peg, 2)}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">P / S 市销率</div><div class="font-bold text-white mt-0.5">${fmtNum(m.ps_ratio, 2, "x")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">自由现金流 FCF</div><div class="font-bold text-emerald-300 mt-0.5">${m.fcf_b != null ? `$${m.fcf_b}B` : "--"}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">FCF / 净利润</div><div class="font-bold text-white mt-0.5">${fmtNum(m.fcf_conversion, 2)}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">净负债 / EBITDA</div><div class="font-bold text-white mt-0.5">${fmtNum(m.net_debt_ebitda, 2, "x")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">毛利率 / 营业率</div><div class="font-bold text-white mt-0.5">${fmtNum(m.gross_margin_pct, 1, "%")} / ${fmtNum(m.op_margin_pct, 1, "%")}</div></div>
            <div class="p-2 rounded bg-slate-900 border border-slate-800/80"><div class="text-[10px] text-slate-400 font-sans">ROE / 营收增速</div><div class="font-bold text-white mt-0.5">${fmtNum(m.roe_pct, 1, "%")} / ${fmtNum(m.rev_growth_pct, 1, "%")}</div></div>
          </div>
        </div>
        <div class="lg:col-span-7 flex flex-col gap-3">
          ${sensHtml || `<div class="p-4 rounded-xl bg-slate-950/90 border border-slate-800 text-xs text-slate-500">当前标的缺乏正向 FCF，无法生成 DCF 敏感性矩阵。</div>`}
          <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
            <div class="text-xs font-semibold text-white">财务质量与“估值陷阱”排雷</div>
            <div class="space-y-1.5">${flagHtml}</div>
            ${dsoHtml}
          </div>
        </div>
      </div>

      <p class="text-[10px] text-slate-500 text-center">${data.disclaimer || ""}</p>
    `;
  }

  async function loadValuation(forceRefresh = false, resetAssumptions = false) {
    const sym = (inputSym.value || "").trim().toUpperCase() || "NVDA";
    inputSym.value = sym;
    if (resetAssumptions) {
      inputWacc.dataset.touched = "0";
      inputGrowth.dataset.touched = "0";
      inputTermG.dataset.touched = "0";
    }
    const qs = new URLSearchParams({ symbol: sym });
    if (forceRefresh) qs.set("refresh", "1");
    if (inputWacc.dataset.touched === "1" && inputWacc.value) qs.set("wacc", inputWacc.value);
    if (inputGrowth.dataset.touched === "1" && inputGrowth.value) qs.set("growth", inputGrowth.value);
    if (inputTermG.dataset.touched === "1" && inputTermG.value) qs.set("term_g", inputTermG.value);

    spinner.classList.remove("hidden");
    badge.textContent = "测算中...";
    try {
      const resp = await fetch(`/api/valuation?${qs.toString()}`);
      const data = await resp.json();
      renderValuation(data);
    } catch (err) {
      renderValuation({ ok: false, error: err.message || String(err) });
    } finally {
      spinner.classList.add("hidden");
    }
  }

  [inputWacc, inputGrowth, inputTermG].forEach(el => {
    if (!el) return;
    el.addEventListener("input", () => { el.dataset.touched = "1"; });
  });

  btnOpen.addEventListener("click", () => {
    const mainSym = (document.getElementById("inputSymbol")?.value || "NVDA").trim().toUpperCase();
    const changed = inputSym.value.trim().toUpperCase() !== mainSym;
    inputSym.value = mainSym;
    modal.classList.remove("hidden");
    loadValuation(false, changed);
  });

  btnClose.addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.add("hidden");
  });
  btnRun.addEventListener("click", () => loadValuation(true, false));
  inputSym.addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadValuation(true, true);
  });
})();
