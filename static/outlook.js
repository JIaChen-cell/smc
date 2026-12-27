(function () {
  const modal = document.getElementById("outlookModal");
  const btnOpen = document.getElementById("btnOpenOutlook");
  const btnClose = document.getElementById("btnCloseOutlook");
  const btnRun = document.getElementById("btnRunOutlook");
  const btnCopy = document.getElementById("btnCopyOutlook");
  const btnCopyAi = document.getElementById("btnCopyOutlookAi");
  const badge = document.getElementById("outlookBadge");
  const meta = document.getElementById("outlookMeta");
  const body = document.getElementById("outlookBody");
  const scopeEl = document.getElementById("outScope");
  const symbolEl = document.getElementById("outSymbol");
  const reviewEl = document.getElementById("outReview");
  const horizonEl = document.getElementById("outHorizon");

  if (!modal || !btnOpen || !body) return;

  let lastData = null;
  let lastQueryKey = "";
  let loading = false;

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fnum(v, digits = 2, suffix = "") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    return Number(v).toFixed(digits) + suffix;
  }

  function spct(v, digits = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "--";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(digits) + "%";
  }

  function toneCls(v) {
    if (Number(v) > 0) return "text-emerald-400";
    if (Number(v) < 0) return "text-rose-400";
    return "text-slate-200";
  }

  function renderDualCurveSvg(curve, sym) {
    if (!Array.isArray(curve) || curve.length < 3) return "";
    const w = 420;
    const hTop = 104;
    const hBot = 54;
    const gap = 12;
    const h = hTop + gap + hBot;
    const padX = 32;
    const plotW = w - padX - 8;

    const aVals = curve.map(p => Number(p.asset_idx || 100));
    const bVals = curve.map(p => Number(p.bench_idx || 100));
    const allIdx = [...aVals, ...bVals];
    const minI = Math.min(...allIdx);
    const maxI = Math.max(...allIdx);
    const spanI = Math.max(1.5, maxI - minI);

    const ddVals = curve.map(p => Number(p.dd_pct || 0));
    const bddVals = curve.map(p => Number(p.bench_dd_pct || 0));
    const minDd = Math.min(-2, ...ddVals, ...bddVals);

    const xAt = i => padX + (i / (curve.length - 1)) * plotW;
    const yTop = v => 8 + (1 - (v - minI) / spanI) * (hTop - 16);
    const yBot = v => hTop + gap + 4 + (v / minDd) * (hBot - 12);

    const aPts = curve.map((p, i) => `${xAt(i).toFixed(1)},${yTop(p.asset_idx).toFixed(1)}`).join(" ");
    const bPts = curve.map((p, i) => `${xAt(i).toFixed(1)},${yTop(p.bench_idx).toFixed(1)}`).join(" ");
    const base100Y = yTop(100);

    const ddPts = curve.map((p, i) => `${xAt(i).toFixed(1)},${yBot(p.dd_pct).toFixed(1)}`).join(" ");
    const ddArea = `${padX},${yBot(0).toFixed(1)} ${ddPts} ${xAt(curve.length - 1).toFixed(1)},${yBot(0).toFixed(1)}`;
    const bddPts = curve.map((p, i) => `${xAt(i).toFixed(1)},${yBot(p.bench_dd_pct).toFixed(1)}`).join(" ");

    const isBench = sym === "SPY";
    const lastA = aVals[aVals.length - 1];
    const lastB = bVals[bVals.length - 1];

    return `
      <div class="rounded-xl bg-slate-950/80 border border-slate-800/80 p-2 space-y-1">
        <div class="flex items-center justify-between text-[10px] px-1">
          <div class="flex items-center gap-3">
            <span class="font-semibold text-slate-300">归一化净值（基准=100）</span>
            <span class="inline-flex items-center gap-1 text-fuchsia-300 font-mono-num"><span class="w-2.5 h-0.5 bg-fuchsia-400 inline-block"></span>${esc(sym)} ${fnum(lastA, 1)}</span>
            ${isBench ? "" : `<span class="inline-flex items-center gap-1 text-slate-400 font-mono-num"><span class="w-2.5 h-0.5 bg-sky-400 inline-block"></span>SPY ${fnum(lastB, 1)}</span>`}
          </div>
          <span class="text-slate-500 font-mono-num">${esc(curve[0].date)} ~ ${esc(curve[curve.length - 1].date)}</span>
        </div>
        <svg viewBox="0 0 ${w} ${h}" class="w-full h-[168px]" preserveAspectRatio="none">
          ${base100Y >= 8 && base100Y <= hTop - 8 ? `<line x1="${padX}" y1="${base100Y.toFixed(1)}" x2="${w - 8}" y2="${base100Y.toFixed(1)}" stroke="#334155" stroke-dasharray="3,3" stroke-width="1"/>` : ""}
          <text x="${padX - 4}" y="14" text-anchor="end" fill="#64748b" font-size="9" font-family="monospace">${fnum(maxI, 0)}</text>
          <text x="${padX - 4}" y="${hTop - 8}" text-anchor="end" fill="#64748b" font-size="9" font-family="monospace">${fnum(minI, 0)}</text>
          ${isBench ? "" : `<polyline points="${bPts}" fill="none" stroke="#38bdf8" stroke-width="1.5" opacity="0.85"></polyline>`}
          <polyline points="${aPts}" fill="none" stroke="#e879f9" stroke-width="2"></polyline>

          <line x1="${padX}" y1="${yBot(0).toFixed(1)}" x2="${w - 8}" y2="${yBot(0).toFixed(1)}" stroke="#334155" stroke-width="1"/>
          <text x="${padX - 4}" y="${yBot(0) + 3}" text-anchor="end" fill="#64748b" font-size="9" font-family="monospace">0%</text>
          <text x="${padX - 4}" y="${h - 4}" text-anchor="end" fill="#fb7185" font-size="9" font-family="monospace">${fnum(minDd, 1)}%</text>
          <polygon points="${ddArea}" fill="rgba(244,63,94,0.18)"></polygon>
          ${isBench ? "" : `<polyline points="${bddPts}" fill="none" stroke="#38bdf8" stroke-width="1" stroke-dasharray="2,2" opacity="0.65"></polyline>`}
          <polyline points="${ddPts}" fill="none" stroke="#fb7185" stroke-width="1.4"></polyline>
          <text x="${padX + 4}" y="${hTop + gap + 12}" fill="#94a3b8" font-size="9">水下回撤 (Underwater Drawdown)</text>
        </svg>
      </div>`;
  }

  function renderPriceRuler(price, o, levels) {
    const wl = o?.watch_levels || {};
    const bandL = Number(o?.band80_low || price * 0.95);
    const bandH = Number(o?.band80_high || price * 1.05);
    const bullT = Number(wl.bull_target || bandH);
    const bearT = Number(wl.bear_target || bandL);
    const s1 = Number(wl.support || price * 0.98);
    const r1 = Number(wl.resistance || price * 1.02);
    const bullTrig = Number(wl.bull_trigger || r1);
    const bearTrig = Number(wl.bear_trigger || s1);

    const pts = [bandL, bandH, bullT, bearT, s1, r1, price, bullTrig, bearTrig].filter(v => v > 0 && Number.isFinite(v));
    const minP = Math.min(...pts) * 0.992;
    const maxP = Math.max(...pts) * 1.008;
    const span = Math.max(0.01, maxP - minP);
    const pct = v => Math.max(2, Math.min(98, ((v - minP) / span) * 100));
    const distStr = v => {
      if (!price || price <= 0) return "";
      const d = ((v / price) - 1) * 100;
      return `${d > 0 ? "+" : ""}${d.toFixed(1)}%`;
    };

    const markers = [
      { label: "偏空目标", val: bearT, dot: "bg-rose-500", text: "text-rose-300", border: "border-rose-500/25", showDist: true },
      { label: "失守警戒", val: bearTrig, dot: "bg-amber-400", text: "text-amber-300", border: "border-amber-500/25", showDist: true },
      { label: "现价", val: price, dot: "bg-white", text: "text-white", border: "border-slate-600", showDist: false },
      { label: "突破确认", val: bullTrig, dot: "bg-cyan-400", text: "text-cyan-300", border: "border-cyan-500/25", showDist: true },
      { label: "偏多目标", val: bullT, dot: "bg-emerald-400", text: "text-emerald-300", border: "border-emerald-500/25", showDist: true },
    ];

    const ticksHtml = markers.map(m => {
      const x = pct(m.val).toFixed(1);
      const isNow = m.label === "现价";
      return `<div class="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 ${isNow ? "z-20" : "z-10"}" style="left:${x}%" title="${esc(m.label)} $${fnum(m.val)}">
        <div class="${isNow ? "w-3 h-3 ring-2 ring-slate-950" : "w-2 h-2 ring-1 ring-slate-950"} rounded-full ${m.dot}"></div>
      </div>`;
    }).join("");

    const legendHtml = markers.map(m => `
      <div class="px-2 py-1.5 rounded-lg bg-slate-900/90 border ${m.border} text-center">
        <div class="flex items-center justify-center gap-1 text-[9.5px] text-slate-400">
          <span class="w-1.5 h-1.5 rounded-full ${m.dot} shrink-0"></span>
          <span class="truncate">${esc(m.label)}</span>
        </div>
        <div class="text-[10.5px] font-bold font-mono-num ${m.text}">$${fnum(m.val)}</div>
        <div class="text-[9px] font-mono-num text-slate-500">${m.showDist ? distStr(m.val) : "基准"}</div>
      </div>`).join("");

    return `
      <div class="p-2.5 rounded-xl bg-slate-950/85 border border-slate-800 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2 text-[10px]">
          <span class="font-semibold text-slate-300">价格区间概率标尺</span>
          <span class="font-mono-num text-slate-400">${esc(o.band_label || "80%区间")} $${fnum(bandL)} – $${fnum(bandH)}</span>
        </div>
        <div class="relative h-6 select-none">
          <div class="absolute left-0 right-0 top-1/2 -translate-y-1/2 h-1.5 rounded-full bg-slate-800"></div>
          <div class="absolute top-1/2 -translate-y-1/2 h-2.5 rounded-full bg-cyan-500/20 border border-cyan-400/40"
               style="left:${pct(bandL).toFixed(1)}%;width:${Math.max(4, pct(bandH) - pct(bandL)).toFixed(1)}%"></div>
          ${ticksHtml}
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-5 gap-1.5">${legendHtml}</div>
      </div>`;
  }

  function renderFactorBars(factors) {
    if (!Array.isArray(factors) || !factors.length) return "";
    const maxAbs = Math.max(20, ...factors.map(f => Math.abs(Number(f.points || 0))));
    const rows = factors.map(f => {
      const pts = Number(f.points || 0);
      const wPct = Math.min(50, (Math.abs(pts) / maxAbs) * 50);
      const isPos = pts >= 0;
      const barStyle = isPos
        ? `left:50%;width:${wPct.toFixed(1)}%`
        : `right:50%;width:${wPct.toFixed(1)}%`;
      const barCls = isPos ? "bg-emerald-500/80" : "bg-rose-500/80";
      return `
        <div class="grid grid-cols-12 items-center gap-2 text-[10px]" title="${esc(f.detail || "")}">
          <div class="col-span-3 text-slate-300 truncate">${esc(f.label)}</div>
          <div class="col-span-7 relative h-3 rounded bg-slate-900 border border-slate-800/80 overflow-hidden">
            <div class="absolute left-1/2 top-0 bottom-0 w-px bg-slate-600"></div>
            <div class="absolute top-0.5 bottom-0.5 rounded-sm ${barCls}" style="${barStyle}"></div>
          </div>
          <div class="col-span-2 text-right font-mono-num font-semibold ${isPos ? "text-emerald-300" : "text-rose-300"}">${pts > 0 ? "+" : ""}${fnum(pts, 1)}</div>
        </div>`;
    }).join("");
    return `
      <div class="p-2.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
        <div class="flex items-center justify-between text-[10px]">
          <span class="font-semibold text-slate-300">多因子得分拆解（偏空 ← 0 → 偏多）</span>
          <span class="text-slate-500">悬停查看明细</span>
        </div>
        <div class="space-y-1">${rows}</div>
      </div>`;
  }

  function renderAttributionBar(attr) {
    if (!attr) return "";
    const m = Number(attr.market_beta_pct || 0);
    const s = Number(attr.style_tilt_pct || 0);
    const a = Number(attr.idio_alpha_pct || 0);
    return `
      <div class="p-2.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
        <div class="text-[10px] font-semibold text-slate-300">三层收益归因（Beta / 风格 / 特质 Alpha）</div>
        <div class="grid grid-cols-3 gap-1.5 text-[10px] font-mono-num">
          <div class="p-1.5 rounded bg-slate-900/90 border border-slate-800">
            <div class="text-slate-500 font-sans">市场 Beta 贡献</div>
            <div class="font-bold ${toneCls(m)}">${spct(m)}</div>
          </div>
          <div class="p-1.5 rounded bg-slate-900/90 border border-slate-800">
            <div class="text-slate-500 font-sans">成长风格倾斜</div>
            <div class="font-bold ${toneCls(s)}">${spct(s)}</div>
          </div>
          <div class="p-1.5 rounded bg-slate-900/90 border border-slate-800">
            <div class="text-slate-500 font-sans">特质 Alpha</div>
            <div class="font-bold ${toneCls(a)}">${spct(a)}</div>
          </div>
        </div>
      </div>`;
  }

  function renderEmpiricalBox(emp, horizonLabel) {
    if (!emp || !emp.ok) return "";
    const hvDiff = emp.hv_vs_vix !== null && emp.hv_vs_vix !== undefined
      ? ` · HV20-VIX ${emp.hv_vs_vix > 0 ? "+" : ""}${fnum(emp.hv_vs_vix, 1)}`
      : "";
    return `
      <div class="p-2.5 rounded-xl bg-slate-950/80 border border-slate-800 space-y-1.5">
        <div class="flex flex-wrap items-center justify-between gap-1 text-[10px]">
          <span class="font-semibold text-indigo-200">近 2 年相似状态实证分布（${esc(emp.regime_label)}）</span>
          <span class="font-mono-num text-slate-400">n=${emp.sample_n} · 胜率 ${fnum(emp.win_rate_pct, 1)}% · 偏度 ${fnum(emp.skew, 2)}${hvDiff}</span>
        </div>
        <div class="grid grid-cols-5 gap-1 text-center text-[10px] font-mono-num">
          <div class="p-1 rounded bg-rose-500/10 border border-rose-500/20"><div class="text-slate-500 font-sans text-[9px]">P10</div><div class="${toneCls(emp.p10_pct)}">${spct(emp.p10_pct, 1)}</div></div>
          <div class="p-1 rounded bg-slate-900 border border-slate-800"><div class="text-slate-500 font-sans text-[9px]">P25</div><div class="${toneCls(emp.p25_pct)}">${spct(emp.p25_pct, 1)}</div></div>
          <div class="p-1 rounded bg-cyan-500/10 border border-cyan-500/25"><div class="text-slate-400 font-sans text-[9px]">中位 P50</div><div class="font-bold ${toneCls(emp.p50_pct)}">${spct(emp.p50_pct, 1)}</div></div>
          <div class="p-1 rounded bg-slate-900 border border-slate-800"><div class="text-slate-500 font-sans text-[9px]">P75</div><div class="${toneCls(emp.p75_pct)}">${spct(emp.p75_pct, 1)}</div></div>
          <div class="p-1 rounded bg-emerald-500/10 border border-emerald-500/20"><div class="text-slate-500 font-sans text-[9px]">P90</div><div class="${toneCls(emp.p90_pct)}">${spct(emp.p90_pct, 1)}</div></div>
        </div>
        <div class="text-[9.5px] text-slate-500">实证${esc(horizonLabel)}命中率（阈值 ±${fnum(emp.thresh_pct, 1)}%）：偏多 ${emp.bull_p}% / 震荡 ${emp.base_p}% / 偏空 ${emp.bear_p}%</div>
      </div>`;
  }

  function renderStressTests(tests) {
    if (!Array.isArray(tests) || !tests.length) return "";
    const cards = tests.map(t => `
      <div class="p-2.5 rounded-xl bg-slate-950/85 border border-rose-500/20 space-y-1">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[11px] font-semibold text-slate-200">${esc(t.scenario)}</span>
          <span class="text-xs font-bold font-mono-num ${toneCls(t.est_impact_pct)}">${spct(t.est_impact_pct)}</span>
        </div>
        <div class="text-[10px] text-slate-400">${esc(t.action)}</div>
        <div class="text-[9px] text-slate-500">${esc(t.note)}</div>
      </div>`).join("");
    return `
      <div class="space-y-1.5">
        <div class="text-[11px] font-bold text-rose-200">压力测试（极端冲击敏感度估算）</div>
        <div class="grid grid-cols-1 md:grid-cols-3 gap-2">${cards}</div>
      </div>`;
  }

  function levelsHtml(levels) {
    const s = (levels?.support || []).slice(0, 4).map(x =>
      `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/25 text-[10px] text-emerald-200 font-mono-num" title="${esc(x.label)}">
        <span class="font-sans text-emerald-300/80">支</span>$${fnum(x.price)} <span class="text-slate-500">(${spct(x.dist_pct, 1)})</span>
      </span>`
    ).join("");
    const r = (levels?.resistance || []).slice(0, 4).map(x =>
      `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-rose-500/10 border border-rose-500/25 text-[10px] text-rose-200 font-mono-num" title="${esc(x.label)}">
        <span class="font-sans text-rose-300/80">阻</span>$${fnum(x.price)} <span class="text-slate-500">(${spct(x.dist_pct, 1)})</span>
      </span>`
    ).join("");
    return `
      <div class="space-y-1.5 pt-1">
        <div class="flex flex-wrap items-center gap-1.5">${s || '<span class="text-[10px] text-slate-500">暂无下方支撑参考</span>'}</div>
        <div class="flex flex-wrap items-center gap-1.5">${r || '<span class="text-[10px] text-slate-500">暂无上方阻力参考</span>'}</div>
      </div>`;
  }

  function renderPack(pack) {
    if (!pack) return "";
    const t = pack.tech || {};
    const r = pack.review || {};
    const kp = r.kpis || {};
    const o = pack.outlook || {};
    const p = o.probabilities || { bull: 0, base: 0, bear: 0 };
    const isBench = pack.symbol === "SPY";
    const notes = (r.notes || []).map(n => `<li class="flex items-start gap-1.5"><span class="text-sky-400 mt-0.5">•</span><span>${esc(n)}</span></li>`).join("");

    const scenStyles = {
      bull: { box: "border-emerald-500/30 bg-emerald-950/15", badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40" },
      base: { box: "border-cyan-500/30 bg-cyan-950/15", badge: "bg-cyan-500/20 text-cyan-300 border-cyan-500/40" },
      bear: { box: "border-rose-500/30 bg-rose-950/15", badge: "bg-rose-500/20 text-rose-300 border-rose-500/40" },
    };

    const scenHtml = (o.scenarios || []).map(s => {
      const st = scenStyles[s.key] || scenStyles.base;
      const logic = (s.logic || []).map(l => `<li>• ${esc(l)}</li>`).join("");
      return `
        <div class="p-2.5 rounded-xl border ${st.box} space-y-1.5">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-bold text-white">${esc(s.name)}</span>
            <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${st.badge}">${p[s.key] ?? s.probability}%</span>
          </div>
          <div class="grid grid-cols-2 gap-1.5 text-[10px] font-mono-num">
            <div class="p-1.5 rounded bg-slate-950/60 border border-slate-800/80">
              <div class="text-slate-500 font-sans text-[9px]">目标参考</div>
              <div class="font-bold text-white text-xs">$${fnum(s.target)}</div>
            </div>
            <div class="p-1.5 rounded bg-slate-950/60 border border-slate-800/80">
              <div class="text-slate-500 font-sans text-[9px]">情景区间</div>
              <div class="font-semibold text-slate-200">$${fnum(s.range_low, 0)}–$${fnum(s.range_high, 0)}</div>
            </div>
          </div>
          <div class="text-[10px] leading-relaxed space-y-0.5">
            <div class="text-slate-200"><span class="text-emerald-300 font-semibold">触发：</span>${esc(s.trigger)}</div>
            <div class="text-slate-200"><span class="text-rose-300 font-semibold">失效：</span>${esc(s.invalidation)}</div>
            <div class="text-slate-300"><span class="text-cyan-300 font-semibold">应对：</span>${esc(s.positioning)}</div>
          </div>
          <ul class="text-[9.5px] text-slate-400 leading-relaxed space-y-0.5">${logic}</ul>
        </div>`;
    }).join("");

    return `
      <section class="rounded-2xl bg-slate-950/85 border border-slate-800 p-4 space-y-3.5">
        <div class="flex flex-wrap items-center justify-between gap-2.5">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-base font-bold text-white font-mono-num">${esc(pack.symbol)}</span>
            <span class="text-xs text-slate-300">${esc(pack.label)}</span>
            <span class="px-2 py-0.5 rounded text-[10px] font-semibold border ${pack.smc?.trend === "BULLISH" ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" : pack.smc?.trend === "BEARISH" ? "bg-rose-500/15 text-rose-300 border-rose-500/30" : "bg-slate-800 text-slate-300 border-slate-700"}">
              SMC ${esc(pack.smc?.trend || "--")}
            </span>
            <span class="text-[11px] text-slate-500">数据截至 ${esc(pack.as_of)}</span>
          </div>
          <div class="flex items-center gap-2">
            <span class="text-sm font-bold text-white font-mono-num">$${fnum(t.price)}</span>
            <span class="text-xs font-mono-num ${toneCls(t.change_pct)}">${spct(t.change_pct)}</span>
            <button type="button" data-out-jump="${esc(pack.symbol)}" class="out-jump-btn px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[10px] text-sky-300 border border-slate-700 transition cursor-pointer">在主图查看</button>
          </div>
        </div>

        <!-- 机构级量化 KPI 指标条 -->
        <div class="grid grid-cols-3 sm:grid-cols-6 lg:grid-cols-9 gap-1.5 text-[10px] font-mono-num">
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">区间收益</div><div class="text-xs font-bold ${toneCls(r.return_pct)}">${spct(r.return_pct)}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">${isBench ? "Beta" : "超额收益"}</div><div class="text-xs font-bold ${isBench ? "text-slate-200" : toneCls(r.excess_return_pct)}">${isBench ? fnum(r.beta) : spct(r.excess_return_pct)}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">Sharpe</div><div class="text-xs font-bold ${toneCls(kp.sharpe)}">${fnum(kp.sharpe)}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">Sortino</div><div class="text-xs font-bold ${toneCls(kp.sortino)}">${fnum(kp.sortino)}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">Calmar</div><div class="text-xs font-bold ${toneCls(kp.calmar)}">${fnum(kp.calmar)}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">最大回撤</div><div class="text-xs font-bold text-rose-300">${fnum(r.max_drawdown_pct, 2, "%")}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">VaR(95%)</div><div class="text-xs font-bold text-amber-300">${fnum(kp.var_95_pct, 2, "%")}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">CVaR(95%)</div><div class="text-xs font-bold text-rose-300">${fnum(kp.cvar_95_pct, 2, "%")}</div></div>
          <div class="p-2 rounded-lg bg-slate-900/90 border border-slate-800"><div class="text-slate-500 font-sans">${isBench ? "年化波动" : "上/下捕获"}</div><div class="text-[11px] font-bold text-slate-200">${isBench ? fnum(r.vol_ann_pct, 1, "%") : `${fnum(kp.up_capture_pct, 0)}/${fnum(kp.down_capture_pct, 0)}%`}</div></div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
          <!-- 左列：复盘、双曲线净值+回撤、三层归因、支撑阻力 -->
          <div class="lg:col-span-5 p-3.5 rounded-xl bg-slate-900/75 border border-slate-800 space-y-2.5">
            <div class="flex items-center justify-between">
              <h3 class="text-xs font-bold text-white">阶段复盘与归因（${esc(r.label)}）</h3>
              <span class="text-[10px] font-mono-num text-slate-500">${esc(r.start_date)} ~ ${esc(r.end_date)}</span>
            </div>
            ${renderDualCurveSvg(r.curve, pack.symbol)}
            ${renderAttributionBar(r.attribution)}
            <ul class="space-y-1 text-[11px] text-slate-300 leading-relaxed">${notes}</ul>
            <div class="pt-2 border-t border-slate-800/80 space-y-1">
              <div class="text-[10px] text-slate-400 flex items-center justify-between">
                <span class="font-semibold text-slate-300">关键支撑 / 阻力参考</span>
                <span class="font-mono-num text-slate-500">均衡 $${fnum(pack.levels?.equilibrium)} · 回撤${r.dd_recovered ? "已修复" : "未修复"} ${r.dd_duration_days}天</span>
              </div>
              ${levelsHtml(pack.levels)}
            </div>
          </div>

          <!-- 右列：前瞻推演、价格概率标尺、多因子瀑布、3情景、实证分布 -->
          <div class="lg:col-span-7 p-3.5 rounded-xl bg-slate-900/75 border border-slate-800 space-y-2.5">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-xs font-bold text-white">${esc(o.horizon_label)}多情景推演</h3>
              <div class="flex flex-wrap items-center gap-1.5 text-[10px] font-mono-num">
                <span class="px-2 py-0.5 rounded bg-slate-950 border border-slate-700 text-slate-200">评分 ${o.score > 0 ? "+" : ""}${o.score}</span>
                <span class="px-2 py-0.5 rounded bg-indigo-500/10 border border-indigo-500/30 text-indigo-200">${esc(o.prob_method || "规则模型")}</span>
                <span class="px-2 py-0.5 rounded bg-fuchsia-500/10 border border-fuchsia-500/30 text-fuchsia-200">${esc(o.posture)}</span>
              </div>
            </div>

            <div class="space-y-1">
              <div class="h-2.5 w-full rounded-full overflow-hidden flex bg-slate-800">
                <div class="bg-emerald-500 h-full" style="width:${p.bull}%"></div>
                <div class="bg-cyan-500 h-full" style="width:${p.base}%"></div>
                <div class="bg-rose-500 h-full" style="width:${p.bear}%"></div>
              </div>
              <div class="flex items-center justify-between text-[10px] font-mono-num text-slate-400">
                <span class="text-emerald-300">偏多 ${p.bull}%</span>
                <span class="text-cyan-300">基准 ${p.base}%</span>
                <span class="text-rose-300">偏空 ${p.bear}%</span>
                <span class="text-slate-500">一致度 ${fnum(o.agreement_pct, 0, "%")} · ${esc(o.confidence_label)}</span>
              </div>
            </div>

            ${renderPriceRuler(t.price, o, pack.levels)}
            ${renderFactorBars(o.factors)}
            <div class="grid grid-cols-1 md:grid-cols-3 gap-2">${scenHtml}</div>
            ${renderEmpiricalBox(o.empirical, o.horizon_label)}

            <div class="flex flex-wrap items-center justify-between gap-2 text-[10px] px-2.5 py-2 rounded-lg bg-slate-950/85 border border-slate-800">
              <span class="text-slate-300">仓位姿态：<strong class="text-fuchsia-200">${esc(o.posture)}</strong></span>
              <span class="font-mono-num text-slate-300">敞口 ${esc(o.gross_exposure_range)} · 单笔风险 ≤ ${fnum(o.risk_per_trade_pct, 2)}%</span>
              <span class="font-mono-num text-slate-400">${kp.info_ratio !== null && kp.info_ratio !== undefined ? `IR ${fnum(kp.info_ratio)}` : `HV20 ${fnum(t.hv20_pct, 1)}%`}</span>
            </div>
          </div>
        </div>

        ${renderStressTests(pack.stress_tests)}
      </section>`;
  }

  function renderCorrHeatmap(cm) {
    if (!cm || !cm.ok || !cm.symbols?.length) {
      return '<div class="text-xs text-slate-500 py-4 text-center">相关性样本不足</div>';
    }
    const syms = cm.symbols;
    const labels = cm.labels || {};
    const cellColor = v => {
      const n = Number(v);
      if (n >= 0.7) return "bg-emerald-500/45 text-white";
      if (n >= 0.35) return "bg-emerald-500/20 text-emerald-200";
      if (n <= -0.5) return "bg-rose-500/45 text-white";
      if (n <= -0.25) return "bg-rose-500/20 text-rose-200";
      return "bg-slate-800/80 text-slate-300";
    };
    const header = `<tr><th class="p-1 text-[9px] text-slate-500"></th>${syms.map(s => `<th class="p-1 text-[9px] font-mono-num text-slate-400 font-semibold">${esc(labels[s] || s)}</th>`).join("")}</tr>`;
    const rows = syms.map((r, ri) => `
      <tr>
        <td class="p-1 text-[9px] font-mono-num text-slate-400 font-semibold text-right pr-1.5">${esc(labels[r] || r)}</td>
        ${syms.map((c, ci) => {
          const val = cm.matrix[ri][ci];
          return `<td class="p-1 text-center rounded text-[9px] font-mono-num ${ri === ci ? "bg-slate-900 text-slate-500" : cellColor(val)}">${ri === ci ? "1.0" : fnum(val, 2)}</td>`;
        }).join("")}
      </tr>`).join("");
    return `
      <div class="space-y-1.5">
        <div class="flex items-center justify-between text-[10px]">
          <span class="font-semibold text-slate-300">${cm.window_days}D 跨资产相关性矩阵</span>
          <span class="text-cyan-300 truncate max-w-[240px]" title="${esc(cm.regime_note)}">${esc(cm.regime_note)}</span>
        </div>
        <table class="w-full border-separate border-spacing-0.5">${header}${rows}</table>
      </div>`;
  }

  function renderRrgChart(rows) {
    if (!Array.isArray(rows) || !rows.length) {
      return '<div class="text-xs text-slate-500 py-4 text-center">板块数据暂缺</div>';
    }
    const w = 340;
    const h = 186;
    const pad = 24;
    const xs = rows.map(r => Number(r.rs_21d || 0));
    const ys = rows.map(r => Number(r.rs_mom || 0));
    const maxX = Math.max(3, ...xs.map(Math.abs)) * 1.18;
    const maxY = Math.max(2, ...ys.map(Math.abs)) * 1.22;
    const xAt = v => pad + ((v + maxX) / (2 * maxX)) * (w - pad * 2);
    const yAt = v => h - pad - ((v + maxY) / (2 * maxY)) * (h - pad * 2);
    const cx = xAt(0);
    const cy = yAt(0);

    const qColors = {
      leading: "#34d399",
      weakening: "#fbbf24",
      lagging: "#fb7185",
      improving: "#38bdf8",
    };

    const dots = rows.map(r => {
      const x = xAt(r.rs_21d);
      const y = yAt(r.rs_mom);
      const col = qColors[r.quadrant] || "#cbd5e1";
      return `
        <g>
          <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.5" fill="${col}" opacity="0.9"></circle>
          <text x="${(x + 6).toFixed(1)}" y="${(y + 3).toFixed(1)}" fill="#e2e8f0" font-size="8.5" font-family="monospace">${esc(r.symbol)}</text>
        </g>`;
    }).join("");

    return `
      <div class="space-y-1.5">
        <div class="flex items-center justify-between text-[10px]">
          <span class="font-semibold text-slate-300">12 板块 RRG 相对轮动象限（vs SPY）</span>
          <span class="text-slate-500">X:21D相对强弱 · Y:动量</span>
        </div>
        <svg viewBox="0 0 ${w} ${h}" class="w-full h-[186px] rounded-xl bg-slate-900/90 border border-slate-800">
          <rect x="${cx}" y="${pad}" width="${w - pad - cx}" height="${cy - pad}" fill="rgba(16,185,129,0.06)"/>
          <rect x="${cx}" y="${cy}" width="${w - pad - cx}" height="${h - pad - cy}" fill="rgba(245,158,11,0.06)"/>
          <rect x="${pad}" y="${cy}" width="${cx - pad}" height="${h - pad - cy}" fill="rgba(244,63,94,0.06)"/>
          <rect x="${pad}" y="${pad}" width="${cx - pad}" height="${cy - pad}" fill="rgba(56,189,248,0.06)"/>
          <line x1="${cx}" y1="${pad}" x2="${cx}" y2="${h - pad}" stroke="#334155" stroke-dasharray="3,3"/>
          <line x1="${pad}" y1="${cy}" x2="${w - pad}" y2="${cy}" stroke="#334155" stroke-dasharray="3,3"/>
          <text x="${w - pad - 4}" y="${pad + 11}" text-anchor="end" fill="#34d399" font-size="8.5">领涨 Leading</text>
          <text x="${w - pad - 4}" y="${h - pad - 5}" text-anchor="end" fill="#fbbf24" font-size="8.5">减弱 Weakening</text>
          <text x="${pad + 4}" y="${h - pad - 5}" fill="#fb7185" font-size="8.5">落后 Lagging</text>
          <text x="${pad + 4}" y="${pad + 11}" fill="#38bdf8" font-size="8.5">改善 Improving</text>
          ${dots}
        </svg>
      </div>`;
  }

  function renderCross(cross) {
    const m = cross?.macro || {};
    const v = cross?.vix || {};
    const reg = cross?.regime || {};
    const cr = reg.credit || {};
    const br = reg.breadth || {};
    const sec = cross?.sectors || {};
    const aux = cross?.aux_assets || {};
    const auxNames = { "DX-Y.NYB": "美元指数", "GLD": "黄金", "TLT": "长债" };
    const auxHtml = Object.keys(aux).map(k => {
      const a = aux[k];
      return `<span class="px-2 py-1 rounded-lg bg-slate-950 border border-slate-800 text-[10px] font-mono-num">
        <span class="text-slate-400 font-sans">${auxNames[k] || k}</span>
        <strong class="text-white ml-1">${fnum(a.price)}</strong>
        <span class="${toneCls(a.chg_5d_pct)} ml-1">5D ${spct(a.chg_5d_pct)}</span>
      </span>`;
    }).join("");
    const lead = (sec.leaders || []).map(r => `<span class="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/25 text-emerald-300 font-mono-num">${esc(r.symbol)} ${spct(r.chg_5d)}</span>`).join(" ");
    const lag = (sec.laggards || []).map(r => `<span class="px-2 py-0.5 rounded bg-rose-500/10 border border-rose-500/25 text-rose-300 font-mono-num">${esc(r.symbol)} ${spct(r.chg_5d)}</span>`).join(" ");

    const ratioBadge = tone => tone === "bull" ? "text-emerald-300" : tone === "bear" ? "text-rose-300" : "text-amber-200";

    return `
      <div class="p-4 rounded-2xl bg-slate-950/85 border border-slate-800 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-xs font-bold text-white">宏观体制（Regime）· 信用利差 · 广度 · 相关性与板块轮动</h3>
          <span class="text-[11px] px-2 py-0.5 rounded bg-cyan-500/10 text-cyan-200 border border-cyan-500/25">${esc(sec.style_summary || "--")}</span>
        </div>

        <div class="grid grid-cols-2 lg:grid-cols-4 gap-2.5 text-xs">
          <div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
            <div class="text-[10px] text-slate-400">10Y 美债收益率</div>
            <div class="text-lg font-bold text-white font-mono-num mt-0.5">${m.ok ? fnum(m.yield_pct, 2, "%") : "--"}</div>
            <div class="text-[10px] text-slate-300 mt-0.5">${esc(m.label || "--")} · ${esc(m.momentum || "--")}</div>
            <div class="text-[10px] font-mono-num text-slate-500 mt-0.5">5D ${m.ok ? fnum(m.chg_5d_bps, 1) : "--"}bp · 1M ${m.ok ? fnum(m.chg_1m_bps, 1) : "--"}bp</div>
          </div>
          <div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
            <div class="text-[10px] text-slate-400">VIX & 期限结构 (VIX/VIX3M)</div>
            <div class="text-lg font-bold text-white font-mono-num mt-0.5">${v.ok ? fnum(v.value) : "--"} <span class="text-xs font-normal text-cyan-300">${v.term_ratio ? `(${fnum(v.term_ratio, 2)})` : ""}</span></div>
            <div class="text-[10px] text-slate-300 mt-0.5">${esc(v.term_label || v.label || "--")}</div>
            <div class="text-[10px] font-mono-num text-slate-500 mt-0.5">1年分位 ${fnum(v.percentile_1y, 0, "%")} · 20D均 ${fnum(v.ma20)}</div>
          </div>
          <div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
            <div class="text-[10px] text-slate-400">信用利差代理 (HYG/IEF)</div>
            <div class="text-lg font-bold font-mono-num mt-0.5 ${ratioBadge(cr.tone)}">${cr.ok ? fnum(cr.ratio, 3) : "--"}</div>
            <div class="text-[10px] mt-0.5 ${ratioBadge(cr.tone)}">${cr.ok ? esc(cr.status) : "数据暂缺"}</div>
            <div class="text-[10px] font-mono-num text-slate-500 mt-0.5">${cr.ok ? `5D ${spct(cr.chg_5d_pct)} · 21D ${spct(cr.chg_21d_pct)}` : "--"}</div>
          </div>
          <div class="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
            <div class="text-[10px] text-slate-400">市场广度 (RSP/SPY 等权比)</div>
            <div class="text-lg font-bold font-mono-num mt-0.5 ${ratioBadge(br.tone)}">${br.ok ? fnum(br.ratio, 3) : "--"}</div>
            <div class="text-[10px] mt-0.5 ${ratioBadge(br.tone)}">${br.ok ? esc(br.status) : "数据暂缺"}</div>
            <div class="text-[10px] font-mono-num text-slate-500 mt-0.5">${br.ok ? `5D ${spct(br.chg_5d_pct)} · 21D ${spct(br.chg_21d_pct)}` : "--"}</div>
          </div>
        </div>

        <div class="grid grid-cols-1 lg:grid-cols-12 gap-3 items-start">
          <div class="lg:col-span-6 p-3 rounded-xl bg-slate-900/70 border border-slate-800 space-y-2">
            ${renderCorrHeatmap(cross?.corr_matrix)}
            <div class="flex flex-wrap gap-1.5 pt-1">${auxHtml}</div>
          </div>
          <div class="lg:col-span-6 p-3 rounded-xl bg-slate-900/70 border border-slate-800 space-y-2">
            ${renderRrgChart(sec?.rows || [])}
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-[10px]">
              <div class="flex flex-wrap items-center gap-1"><span class="text-emerald-300 font-semibold">5D主线:</span>${lead || "--"}</div>
              <div class="flex flex-wrap items-center gap-1"><span class="text-rose-300 font-semibold">5D落后:</span>${lag || "--"}</div>
            </div>
          </div>
        </div>
      </div>`;
  }

  function renderCatalysts(cross) {
    const earnings = cross?.upcoming_earnings || [];
    const news = cross?.catalysts || [];
    const earnHtml = earnings.length ? earnings.map(e => `
      <span class="px-2.5 py-1 rounded-lg bg-amber-500/10 border border-amber-500/25 text-[11px] font-mono-num">
        <strong class="text-amber-200">${esc(e.symbol)}</strong>
        <span class="text-slate-200 ml-1.5">${esc(e.date)}</span>
        <span class="text-amber-300/80 ml-1">(${e.days_away}天后)</span>
      </span>`).join("") : '<span class="text-xs text-slate-500">未来 90 天暂无返回的重点财报日期</span>';

    const toneTag = t => {
      if (t === "偏紧/利空") return "bg-rose-500/15 text-rose-300 border-rose-500/30";
      if (t === "偏松/利多") return "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";
      return "bg-slate-800 text-slate-300 border-slate-700";
    };

    const newsHtml = news.length ? news.map(n => `
      <div class="p-2.5 rounded-xl bg-slate-900/85 border border-slate-800 hover:border-slate-700 transition space-y-1">
        <div class="flex flex-wrap items-center justify-between gap-1.5 text-[10px]">
          <div class="flex items-center gap-1.5">
            <span class="px-1.5 py-0.5 rounded border text-[9px] font-semibold ${toneTag(n.tone)}">${esc(n.topic || "市场")} · ${esc(n.tone || "中性")}</span>
            <span class="text-slate-500">${esc(n.symbol || "")}</span>
          </div>
          <span class="font-mono-num text-slate-500">${esc(n.published_at || "")}</span>
        </div>
        <div class="text-xs text-slate-200 leading-snug">
          ${n.link ? `<a href="${esc(n.link)}" target="_blank" rel="noopener noreferrer" class="hover:text-sky-300 transition">${esc(n.title)}</a>` : esc(n.title)}
        </div>
      </div>`).join("") : '<div class="text-xs text-slate-500 py-3 text-center">外部新闻源暂不可用或已过滤低质标题；请结合财报日历人工核对。</div>';

    return `
      <div class="grid grid-cols-1 lg:grid-cols-12 gap-3.5">
        <div class="lg:col-span-5 p-4 rounded-2xl bg-slate-950/85 border border-slate-800 space-y-3">
          <h3 class="text-xs font-bold text-white">未来财报催化与风控纪律</h3>
          <div class="flex flex-wrap gap-2">${earnHtml}</div>
          <p class="text-[11px] text-slate-400 leading-relaxed">基金经理纪律：临近财报期的高 Beta 标的隐含更大跳空风险，常规 ATR 止损无法覆盖隔夜缺口；事件前主动缩减风险预算，比事后止损更有效。</p>
        </div>
        <div class="lg:col-span-7 p-4 rounded-2xl bg-slate-950/85 border border-slate-800 space-y-2">
          <h3 class="text-xs font-bold text-white">已清洗市场催化新闻（自动过滤噪音 · 中文主题/情绪标签）</h3>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-2">${newsHtml}</div>
        </div>
      </div>`;
  }

  function render(data) {
    lastData = data;
    const brief = data.brief || {};
    const p = (brief.paragraphs || []).map(t => `<p class="text-xs sm:text-[13px] text-slate-200 leading-relaxed">${esc(t)}</p>`).join("");
    body.innerHTML = `
      <div class="p-4 rounded-2xl bg-gradient-to-r from-fuchsia-950/45 via-slate-950 to-indigo-950/40 border border-fuchsia-500/35 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span class="text-sm sm:text-base font-bold text-fuchsia-100">${esc(brief.headline || "基金经理复盘与前瞻")}</span>
          <span class="text-[11px] font-mono-num text-slate-400">${esc(data.generated_at)} · ${data.cached ? "5分钟缓存" : "最新计算"}</span>
        </div>
        <div class="space-y-1.5">${p}</div>
      </div>

      ${renderCross(data.cross)}

      ${data.asset ? renderPack(data.asset) : ""}
      ${data.market && (!data.asset || data.asset.symbol !== data.market.symbol) ? renderPack(data.market) : ""}

      ${renderCatalysts(data.cross)}

      <p class="text-[10px] text-slate-500 text-center pb-1">${esc(data.disclaimer || "")}</p>
    `;
  }

  function packToMarkdown(pack) {
    if (!pack) return "";
    const r = pack.review || {};
    const kp = r.kpis || {};
    const o = pack.outlook || {};
    const p = o.probabilities || {};
    const attr = r.attribution || {};
    const emp = o.empirical || {};
    const lines = [
      `## ${pack.label}`,
      `现价 $${fnum(pack.tech?.price)} · 数据截至 ${pack.as_of} · SMC ${pack.smc?.trend} · RSI ${fnum(pack.tech?.rsi14, 1)}`,
      "",
      "### 阶段复盘与机构级风控",
      `- ${r.label}收益 ${spct(r.return_pct)} | 超额 ${spct(r.excess_return_pct)} | 最大回撤 ${r.max_drawdown_pct}%（${r.dd_recovered ? "已修复" : "未修复"} ${r.dd_duration_days}天）`,
      `- Sharpe ${fnum(kp.sharpe)} | Sortino ${fnum(kp.sortino)} | Calmar ${fnum(kp.calmar)} | IR ${fnum(kp.info_ratio)}`,
      `- 95% VaR ${fnum(kp.var_95_pct)}% | 95% CVaR ${fnum(kp.cvar_95_pct)}% | Beta ${fnum(r.beta)} | 相关性 ${fnum(r.corr)} | 上/下捕获 ${fnum(kp.up_capture_pct, 0)}/${fnum(kp.down_capture_pct, 0)}%`,
      `- 三层归因：${attr.note || "--"}`,
      "",
      "### 前瞻推演与实证校准",
      `- 概率：偏多 ${p.bull}% / 基准 ${p.base}% / 偏空 ${p.bear}%（${o.prob_method || ""}） · 评分 ${o.score}`,
      emp.ok ? `- 实证分布（${emp.regime_label}, n=${emp.sample_n}）：P10 ${spct(emp.p10_pct, 1)} / P50 ${spct(emp.p50_pct, 1)} / P90 ${spct(emp.p90_pct, 1)} · 胜率 ${emp.win_rate_pct}% · 偏度 ${emp.skew}` : "",
      `- 仓位姿态：${o.posture} · 敞口 ${o.gross_exposure_range} · 单笔风险 ≤ ${o.risk_per_trade_pct}%`,
      `- ${o.band_label || "80%波动带"}：$${fnum(o.band80_low)} – $${fnum(o.band80_high)}`,
      ...(o.scenarios || []).map(s =>
        `- **${s.name}（${s.probability}%）**：目标 $${fnum(s.target)}；触发：${s.trigger}；失效：${s.invalidation}`
      ),
      "",
      "### 压力测试",
      ...(pack.stress_tests || []).map(t => `- ${t.scenario}：估算 ${spct(t.est_impact_pct)}（${t.action}）`),
    ];
    return lines.filter(Boolean).join("\n");
  }

  function buildMarkdown(data) {
    const cr = data.cross?.regime?.credit || {};
    const br = data.cross?.regime?.breadth || {};
    const v = data.cross?.vix || {};
    const lines = [
      `# 华尔街投委会级复盘与前瞻（${data.generated_at}）`,
      `> **${data.brief?.headline || ""}**`,
      "",
      ...(data.brief?.paragraphs || []),
      "",
      "## 宏观体制与相关性",
      `- ${data.cross?.macro_overlay?.summary || "--"}`,
      `- 信用 HYG/IEF：${cr.ok ? `${cr.status} (5D ${spct(cr.chg_5d_pct)})` : "暂缺"} | 广度 RSP/SPY：${br.ok ? `${br.status} (5D ${spct(br.chg_5d_pct)})` : "暂缺"}`,
      `- VIX 期限结构：${v.term_ratio ? `VIX/VIX3M ${fnum(v.term_ratio, 2)} (${v.term_label})` : "暂缺"}`,
      `- 60D 相关性体制：${data.cross?.corr_matrix?.regime_note || "--"}`,
      `- 板块风格：${data.cross?.sectors?.style_summary || "--"} | 领涨：${(data.cross?.sectors?.leaders || []).map(x => `${x.symbol}(${spct(x.chg_5d)})`).join("、")}`,
      "",
      packToMarkdown(data.asset),
      "",
      data.market && (!data.asset || data.asset.symbol !== data.market.symbol) ? packToMarkdown(data.market) : "",
      "",
      "## 近期财报日程",
      (data.cross?.upcoming_earnings || []).map(e => `- ${e.symbol}: ${e.date}（${e.days_away}天后）`).join("\n") || "- 暂无",
      "",
      `*${data.disclaimer || ""}*`,
    ];
    return lines.filter((v2, i, arr) => !(v2 === "" && arr[i - 1] === "")).join("\n");
  }

  function buildAiPrompt(data) {
    const md = buildMarkdown(data);
    return [
      "你现在是一家全球宏观对冲基金的资深组合经理（PM）与首席风控官（CRO）联合评审团。请基于下面这套本地量化模型产出的机构级复盘与前瞻报告，做一次冷静、犀利、带反方视角的投资委员会（IC）评审。",
      "",
      "请严格做到：",
      "1. 用大白话给出 3 行执行摘要（当前市场体制、核心矛盾、仓位怎么摆）。",
      "2. 审视三层收益归因（Beta / 风格 / 特质 Alpha）与 Sharpe/Sortino/VaR/CVaR，指出是否有隐藏风险或虚假繁荣。",
      "3. 质疑并校准模型给出的偏多/基准/偏空概率，给出你调整后的三档概率（合计 100%）与理由。",
      "4. 对照压力测试结果，补充 1 个模型未涵盖的宏观/微观黑天鹅风险及应对路径。",
      "5. 给出分档执行清单（触发价 / 失效认错位 / 仓位上限 / 未来 5–20 个交易日重点盯盘的 5 个可验证指标）。",
      "不要编造输入中没有的实时数据。",
      "",
      "以下是本地模型完整报告：",
      "-----",
      md,
    ].join("\n");
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {}
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return ok;
    } catch (_) {
      return false;
    }
  }

  function buildParams(forceRefresh) {
    const scope = scopeEl ? scopeEl.value : "both";
    const sym = (symbolEl?.value || "QQQ").trim().toUpperCase() || "QQQ";
    return {
      scope,
      symbol: sym,
      review: reviewEl ? reviewEl.value : "1m",
      horizon: horizonEl ? horizonEl.value : "1m",
      refresh: forceRefresh ? "1" : "0",
    };
  }

  async function loadData(forceRefresh = false) {
    if (loading) return;
    loading = true;
    const params = buildParams(forceRefresh);
    const qs = new URLSearchParams(params).toString();
    if (btnRun) btnRun.disabled = true;
    badge.textContent = "生成中...";
    badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-sky-500/15 text-sky-300 border border-sky-500/30";
    if (!lastData) {
      body.innerHTML = '<div class="py-16 text-center text-xs text-slate-300 space-y-2"><div class="font-semibold">正在拉取行情、信用利差、广度、VIX期限结构、60D相关性与历史实证分布...</div><div class="text-slate-500">首次生成约需 6–15 秒，完成后可切换窗口秒开</div></div>';
    }
    try {
      const resp = await fetch(`/api/outlook?${qs}`);
      const json = await resp.json();
      if (!resp.ok || !json.ok) throw new Error(json.error || "复盘与预判接口返回异常");
      lastData = json;
      lastQueryKey = `${params.scope}|${params.symbol}|${params.review}|${params.horizon}`;
      render(json);
      badge.textContent = json.cached ? "已生成 · 缓存" : "已生成";
      badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
      if (meta) meta.textContent = `生成于 ${json.generated_at} · 复盘 ${reviewEl?.selectedOptions?.[0]?.textContent || ""} · 预判 ${json.horizon_label} · 机构级量化模型`;
    } catch (err) {
      badge.textContent = "生成失败";
      badge.className = "px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30";
      body.innerHTML = `<div class="py-16 text-center text-xs space-y-3"><div class="text-rose-300">生成失败：${esc(err.message || err)}</div><button type="button" id="btnRetryOutlook" class="px-3 py-1.5 rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 text-white text-xs font-semibold cursor-pointer">重试</button></div>`;
      const retry = document.getElementById("btnRetryOutlook");
      if (retry) retry.addEventListener("click", () => loadData(true));
    } finally {
      loading = false;
      if (btnRun) btnRun.disabled = false;
    }
  }

  function flashButtonText(btn, text) {
    if (!btn) return;
    const orig = btn.textContent;
    btn.textContent = text;
    setTimeout(() => { btn.textContent = orig; }, 1600);
  }

  btnOpen.addEventListener("click", () => {
    modal.classList.remove("hidden");
    if (symbolEl && !symbolEl.value.trim()) symbolEl.value = "QQQ";
    const p = buildParams(false);
    const key = `${p.scope}|${p.symbol}|${p.review}|${p.horizon}`;
    if (!lastData || key !== lastQueryKey) loadData(false);
  });

  const closeModal = () => modal.classList.add("hidden");
  if (btnClose) btnClose.addEventListener("click", closeModal);
  modal.addEventListener("click", e => { if (e.target === modal) closeModal(); });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && !modal.classList.contains("hidden")) closeModal();
  });

  if (btnRun) btnRun.addEventListener("click", () => loadData(true));
  [scopeEl, reviewEl, horizonEl].forEach(el => {
    if (el) el.addEventListener("change", () => loadData(false));
  });
  if (symbolEl) {
    symbolEl.addEventListener("input", () => { symbolEl.dataset.manual = "1"; });
    symbolEl.addEventListener("keydown", e => { if (e.key === "Enter") loadData(false); });
  }

  document.querySelectorAll(".out-quick-sym").forEach(btn => {
    btn.addEventListener("click", () => {
      const sym = btn.getAttribute("data-sym");
      if (symbolEl && sym) {
        symbolEl.value = sym;
        loadData(false);
      }
    });
  });

  if (btnCopy) {
    btnCopy.addEventListener("click", async () => {
      if (!lastData) return;
      const text = buildMarkdown(lastData);
      const ok = await copyText(text).catch(() => false);
      flashButtonText(btnCopy, ok ? "已复制" : "已打开手动复制");
      if (!ok) window.prompt("剪贴板权限受限，请按 Ctrl/Cmd + C 复制以下报告：", text);
    });
  }
  if (btnCopyAi) {
    btnCopyAi.addEventListener("click", async () => {
      if (!lastData) return;
      const text = buildAiPrompt(lastData);
      const ok = await copyText(text).catch(() => false);
      flashButtonText(btnCopyAi, ok ? "已复制复核指令" : "已打开手动复制");
      if (!ok) window.prompt("剪贴板权限受限，请按 Ctrl/Cmd + C 复制以下指令：", text);
    });
  }

  body.addEventListener("click", e => {
    const btn = e.target.closest(".out-jump-btn");
    if (!btn) return;
    const sym = btn.getAttribute("data-out-jump");
    const input = document.getElementById("inputSymbol");
    const analyzeBtn = document.getElementById("btnAnalyze");
    if (input && analyzeBtn && sym) {
      input.value = sym;
      closeModal();
      analyzeBtn.click();
    }
  });
})();
