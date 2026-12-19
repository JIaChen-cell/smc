const state = {
  data: null,
  paperAccount: null,
  interval: '4h',
  viewStart: 0,
  viewCount: 95,
  isDragging: false,
  dragStartX: 0,
  dragStartViewStart: 0,
  mouseX: null,
  mouseY: null,
  highlightZoneId: null,
  highlightStructIdx: null,
  activeTab: 'plan',
  selectedPlanId: 'plan_a',
  isQuoteFetching: false,
  lastScanData: null,
  scanSortKey: 'default',
  scanSortDir: 'desc'
};

const TIMEFRAME_DEFAULT_FVG = {
  '15m': 0.05,
  '1h':  0.08,
  '4h':  0.10,
  '1d':  0.20,
  '1wk': 0.30
};

const DEFAULT_WATCHLIST = ['NVDA', 'AAPL', 'TSLA', 'MSFT', 'META', 'AMD', 'QQQ', 'SPY'];
const WATCHLIST_STORAGE_KEY = 'smc_quick_watchlist';

function loadWatchlist() {
  try {
    const raw = localStorage.getItem(WATCHLIST_STORAGE_KEY);
    if (!raw) return [...DEFAULT_WATCHLIST];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return [...new Set(parsed.map(s => String(s).trim().toUpperCase()).filter(Boolean))];
    }
  } catch (e) {
    // 忽略本地存储异常
  }
  return [...DEFAULT_WATCHLIST];
}

function saveWatchlist(list) {
  try {
    localStorage.setItem(WATCHLIST_STORAGE_KEY, JSON.stringify(list));
  } catch (e) {
    // 忽略本地存储异常
  }
}

function renderWatchlist() {
  const bar = document.getElementById('watchlistBar');
  if (!bar) return;
  const list = loadWatchlist();
  if (list.length === 0) {
    bar.innerHTML = '<span class="text-slate-600 text-[11px]">暂无自选，可在扫描器中点击「添加自选」</span>';
    return;
  }
  bar.innerHTML = list.map(sym => `
    <span class="watch-chip inline-flex items-center gap-1 pl-2.5 pr-1 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">
      <button type="button" data-sym="${sym}" class="watch-pill cursor-pointer hover:text-sky-300 transition">${sym}</button>
      <button type="button" data-del-sym="${sym}" title="从自选移除 ${sym}"
              class="btn-del-watch w-4 h-4 rounded flex items-center justify-center text-slate-400 hover:text-rose-400 hover:bg-rose-500/15 transition cursor-pointer leading-none">×</button>
    </span>
  `).join('');

  bar.querySelectorAll('.watch-pill').forEach(btn => {
    btn.addEventListener('click', () => {
      document.getElementById('inputSymbol').value = btn.dataset.sym;
      fetchAnalysis();
    });
  });

  bar.querySelectorAll('.btn-del-watch').forEach(btn => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      removeFromWatchlist(btn.dataset.delSym);
    });
  });
}

function addToWatchlist(sym) {
  const clean = String(sym || '').trim().toUpperCase();
  if (!clean) return false;
  const list = loadWatchlist();
  if (list.includes(clean)) {
    showToast(`${clean} 已在快捷自选中`, 'info');
    return false;
  }
  list.push(clean);
  saveWatchlist(list);
  renderWatchlist();
  showToast(`已将 ${clean} 添加到快捷自选`, 'success');
  return true;
}

function removeFromWatchlist(sym) {
  const clean = String(sym || '').trim().toUpperCase();
  const list = loadWatchlist().filter(item => item !== clean);
  saveWatchlist(list);
  renderWatchlist();
  syncScannerWatchButtons();
  showToast(`已移除自选 ${clean}`, 'info');
}

function syncScannerWatchButtons() {
  const set = new Set(loadWatchlist());
  document.querySelectorAll('.btn-add-watch').forEach(btn => {
    const sym = btn.dataset.addSym;
    const added = set.has(sym);
    btn.textContent = added ? '已添加' : '添加自选';
    btn.disabled = added;
    btn.className = added
      ? 'btn-add-watch px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-[11px] font-semibold cursor-default'
      : 'btn-add-watch px-2.5 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[11px] font-semibold transition cursor-pointer';
  });
}

function showToast(msg, type = 'info') {
  const el = document.getElementById('toastBanner');
  const styles = {
    info: 'bg-slate-900/95 border-sky-500/40 text-sky-200',
    success: 'bg-emerald-950/95 border-emerald-500/40 text-emerald-200',
    warning: 'bg-amber-950/95 border-amber-500/40 text-amber-200',
    error: 'bg-rose-950/95 border-rose-500/40 text-rose-200'
  };
  el.className = `fixed bottom-5 right-5 z-50 max-w-md px-4 py-3 rounded-xl border shadow-2xl backdrop-blur text-xs font-medium transition-all ${styles[type] || styles.info}`;
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add('hidden'), 4200);
}

async function fetchAnalysis() {
  const symbol = document.getElementById('inputSymbol').value.trim().toUpperCase() || 'NVDA';
  const swingLen = parseInt(document.getElementById('inputSwing').value, 10) || 4;
  const minFvgPct = (parseFloat(document.getElementById('inputMinFvg').value) || 0) / 100.0;

  const btn = document.getElementById('btnAnalyze');
  const spinner = document.getElementById('spinnerIcon');
  btn.disabled = true;
  spinner.classList.remove('hidden');

  try {
    const params = new URLSearchParams({
      symbol,
      interval: state.interval,
      swing_length: swingLen,
      min_fvg: minFvgPct
    });
    const resp = await fetch(`/api/analyze?${params.toString()}`);
    const json = await resp.json();

    if (!json.ok) {
      throw new Error(json.error || '分析失败');
    }

    state.data = json;
    state.paperAccount = json.paper_account || state.paperAccount;
    state.highlightZoneId = null;
    state.highlightStructIdx = null;
    state.selectedPlanId = 'plan_a';

    const total = json.candles.length;
    state.viewCount = Math.min(total, 95);
    state.viewStart = Math.max(0, total - state.viewCount);

    updateSummaryCards();
    renderSidePanel();
    drawChart();

    if (json.is_mock) {
      showToast(`网络拉取受限，已自动切换为模拟数据 (${json.warning})`, 'warning');
    }
  } catch (err) {
    showToast(`请求出错: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
    spinner.classList.add('hidden');
  }
}

async function saveHighResPng() {
  try {
    const resp = await fetch('/api/save_png');
    const json = await resp.json();
    if (json.ok) {
      showToast(`高清图表已保存至: ${json.path}`, 'success');
    } else {
      showToast(`保存失败: ${json.error}`, 'error');
    }
  } catch (err) {
    showToast(`保存失败: ${err.message}`, 'error');
  }
}

function updateSummaryCards() {
  const d = state.data;
  if (!d) return;

  document.getElementById('hudTitle').textContent = d.data_label;
  document.getElementById('statPrice').textContent = `$${d.latest_close.toFixed(2)}`;

  const chgEl = document.getElementById('statChange');
  const sign = d.change_pct >= 0 ? '+' : '';
  chgEl.textContent = `${sign}${d.change_pct.toFixed(2)}%`;
  chgEl.className = `text-xs font-semibold font-mono-num ${d.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;

  const sessEl = document.getElementById('statSession');
  if (sessEl) {
    const sess = d.quote_session || '--';
    const sessStyles = {
      '盘中': 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30',
      '盘前': 'bg-sky-500/20 text-sky-300 border border-sky-500/30',
      '盘后': 'bg-amber-500/20 text-amber-300 border border-amber-500/30',
      '夜盘': 'bg-indigo-500/20 text-indigo-300 border border-indigo-500/30',
      '休市': 'bg-slate-800 text-slate-400 border border-slate-700'
    };
    sessEl.textContent = sess;
    sessEl.className = `px-1.5 py-0.5 rounded text-[10px] font-semibold ${sessStyles[sess] || 'bg-slate-800 text-slate-300'}`;
  }
  const metaEl = document.getElementById('statQuoteMeta');
  if (metaEl) {
    metaEl.textContent = `${d.quote_source || '实时行情'} · ${d.quote_time || '--'}`;
  }

  const trendEl = document.getElementById('statTrend');
  if (d.current_trend === 'BULLISH') {
    trendEl.textContent = 'BULLISH 多头结构';
    trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30';
  } else if (d.current_trend === 'BEARISH') {
    trendEl.textContent = 'BEARISH 空头结构';
    trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-rose-500/15 text-rose-400 border border-rose-500/30';
  } else {
    trendEl.textContent = 'NEUTRAL 震荡中性';
    trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-slate-800 text-slate-300';
  }

  const htfMetaEl = document.getElementById('statHtfMeta');
  if (htfMetaEl) {
    const htf = d.htf_context;
    const dr = d.dealing_range;
    const htfText = htf && htf.interval
      ? `${htf.interval.toUpperCase()} ${htf.trend === 'BULLISH' ? '多头' : (htf.trend === 'BEARISH' ? '空头' : '震荡')}`
      : 'HTF --';
    const zoneLabel = dr && dr.zone
      ? `${dr.zone === 'DISCOUNT' ? '折价' : (dr.zone === 'PREMIUM' ? '溢价' : '均衡')} ${dr.price_pct}%`
      : '区间 --';
    htfMetaEl.textContent = `${htfText} · ${zoneLabel}`;
  }

  const activeFvgs = d.fvgs.filter(f => !f.is_inverted && !f.mitigated);
  const activeIfvgs = d.fvgs.filter(f => f.is_inverted && !f.ifvg_mitigated && !f.ifvg_invalidated);

  document.getElementById('statActiveFvg').textContent = activeFvgs.length;
  document.getElementById('statActiveIfvg').textContent = activeIfvgs.length;
  document.getElementById('tabCountZones').textContent = activeFvgs.length + activeIfvgs.length;
  document.getElementById('tabCountStruct').textContent = d.structures.length;
  document.getElementById('tabCountSwings').textContent = d.swings.length;
  if (state.paperAccount) {
    document.getElementById('tabCountPos').textContent = state.paperAccount.positions.length;
  }
}

function focusChartOnIndex(targetIdx) {
  if (!state.data) return;
  const total = state.data.candles.length;
  const half = Math.floor(state.viewCount / 2);
  state.viewStart = Math.max(0, Math.min(total - state.viewCount, targetIdx - half));
  drawChart();
}

function renderSidePanel() {
  const container = document.getElementById('panelContent');
  const hintEl = document.getElementById('panelHint');
  const d = state.data;
  if (!d) return;

  container.innerHTML = '';

  if (state.activeTab === 'plan') {
    hintEl.textContent = '🎯 点击任意交易计划卡片，即可在左侧 K 线图中实时预览该计划的入场/止损/止盈点位。';
    const tp = d.trading_plan;
    if (!tp) return;

    const probs = tp.probabilities;
    const bt = tp.backtest;
    const plans = tp.plans || (tp.primary_plan ? [tp.primary_plan] : []);

    const sampleNote = bt.total_samples > 0
      ? `实测 ${bt.total_samples} 笔 · 含 ${bt.cost_r ?? 0.05}R 成本 / ${bt.max_hold_bars ?? 40}K超时`
      : '暂无已完结回测样本（不采用虚高默认值）';
    const fmtWr = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? '--' : `${Number(v).toFixed(1)}%`;
    const fmtExp = (v) => {
      if (v === null || v === undefined || Number.isNaN(Number(v))) return '--';
      const num = Number(v);
      return `${num >= 0 ? '+' : ''}${num.toFixed(2)}R`;
    };
    const isRangeRegime = Boolean(tp.is_range_regime);

    const di = d.direction_indicators;
    let momentumCardHtml = '';
    if (di && di.consensus) {
      const cs = di.consensus;
      const csStyles = {
        strong_bull: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
        bull: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
        neutral: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
        bear: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
        strong_bear: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
      };
      const dirColor = (dir) => dir === 'BULL' ? 'text-emerald-400' : (dir === 'BEAR' ? 'text-rose-400' : 'text-slate-300');
      const rocSign = di.roc.value >= 0 ? '+' : '';
      const histSign = di.macd.hist >= 0 ? '+' : '';
      const barPct = Math.max(4, Math.min(96, Math.round((cs.net_score + 100) / 2)));
      const primaryPlan = plans[0];
      const momBull = cs.net_score >= 25;
      const momBear = cs.net_score <= -25;
      const htfTrend = (d.htf_context && d.htf_context.trend) ? d.htf_context.trend : null;
      const htfTf = (d.htf_context && d.htf_context.interval) ? d.htf_context.interval.toUpperCase() : '';
      let conflictBanner = '';
      if (primaryPlan && ((momBull && primaryPlan.side === 'SHORT') || (momBear && primaryPlan.side === 'LONG'))) {
        const momTxt = momBull ? '偏多' : '偏空';
        const planTxt = primaryPlan.side === 'LONG' ? '做多' : '做空';
        const htfNote = htfTrend ? `高周期 ${htfTf} 仍处 ${htfTrend === 'BULLISH' ? '多头' : (htfTrend === 'BEARISH' ? '空头' : '震荡')}` : '结构与缺口分布相反';
        conflictBanner = `<div class="px-2 py-1.5 rounded-lg bg-amber-950/35 border border-amber-500/35 text-[10px] text-amber-200 leading-snug">⚠️ 周期/方向分歧：本周期动量${momTxt}，但 ${htfNote}，Plan A 仍偏${planTxt}——建议等小周期确认或轻仓应对。</div>`;
      }
      momentumCardHtml = `
      <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
        <div class="flex items-center justify-between gap-2">
          <span class="text-xs font-semibold text-slate-200">动量与方向共振 (${cs.bull_votes}多 / ${cs.bear_votes}空 / ${cs.neutral_votes}平)</span>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${csStyles[cs.level] || csStyles.neutral}">${cs.label}</span>
        </div>
        <div class="w-full h-1.5 rounded-full bg-slate-800 relative overflow-hidden">
          <div class="absolute left-1/2 top-0 bottom-0 w-px bg-slate-500/70"></div>
          <div style="width: ${barPct}%" class="h-full transition-all ${cs.net_score >= 20 ? 'bg-emerald-500' : (cs.net_score <= -20 ? 'bg-rose-500' : 'bg-amber-500')}"></div>
        </div>
        <div class="grid grid-cols-3 gap-1.5 text-[11px] font-mono-num">
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">EMA 排列</div>
            <div class="font-bold ${dirColor(di.ema.dir)}">${di.ema.label}</div>
            <div class="text-[9px] text-slate-500">20:${di.ema.ema20.toFixed(1)}</div>
          </div>
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">MACD</div>
            <div class="font-bold ${dirColor(di.macd.dir)}">${di.macd.label}</div>
            <div class="text-[9px] text-slate-500">柱 ${histSign}${di.macd.hist.toFixed(2)}</div>
          </div>
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">RSI (14)</div>
            <div class="font-bold ${dirColor(di.rsi.dir)}">${di.rsi.value.toFixed(1)}</div>
            <div class="text-[9px] text-slate-500 font-sans">${di.rsi.label}</div>
          </div>
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">ADX (14)</div>
            <div class="font-bold ${dirColor(di.adx.dir)}">${di.adx.value.toFixed(1)}</div>
            <div class="text-[9px] text-slate-500 font-sans">${di.adx.label}</div>
          </div>
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">ROC(10)动量</div>
            <div class="font-bold ${dirColor(di.roc.dir)}">${rocSign}${di.roc.value.toFixed(2)}%</div>
            <div class="text-[9px] text-slate-500 font-sans">${di.roc.label}</div>
          </div>
          <div class="p-1.5 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-500 font-sans">量比 (Vol)</div>
            <div class="font-bold ${di.volume.ratio >= 1.5 ? 'text-amber-300' : 'text-slate-200'}">${di.volume.ratio.toFixed(2)}x</div>
            <div class="text-[9px] text-slate-500 font-sans">${di.volume.label}</div>
          </div>
        </div>
        ${conflictBanner}
      </div>`;
    }

    const planCardsHtml = plans.map(plan => {
      const isLong = plan.side === 'LONG';
      const isSelected = state.selectedPlanId === plan.id;
      const curP = Number(d.latest_close || 0);
      const inEntryZone = curP >= plan.entry_low && curP <= plan.entry_high;
      let triggerBadgeHtml = '';
      if (curP > 0) {
        if (inEntryZone) {
          const optDiff = plan.entry_optimal - curP;
          const optSign = optDiff >= 0 ? '+' : '';
          triggerBadgeHtml = `
            <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-cyan-500/15 border border-cyan-400/40 text-[11px] font-mono-num">
              <span class="font-bold text-cyan-300 font-sans">● 已进入触发区</span>
              <span class="text-cyan-200">距最佳挂单 ${optSign}$${optDiff.toFixed(2)}</span>
            </div>
          `;
        } else if (curP < plan.entry_low) {
          const pts = plan.entry_low - curP;
          const pct = (pts / curP) * 100;
          triggerBadgeHtml = `
            <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-sky-500/10 border border-sky-500/30 text-[11px] font-mono-num">
              <span class="text-slate-300 font-sans">距触发还差</span>
              <span class="font-bold text-sky-300">需上涨 +$${pts.toFixed(2)} (+${pct.toFixed(2)}%)</span>
            </div>
          `;
        } else {
          const pts = curP - plan.entry_high;
          const pct = (pts / curP) * 100;
          triggerBadgeHtml = `
            <div class="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-[11px] font-mono-num">
              <span class="text-slate-300 font-sans">距触发还差</span>
              <span class="font-bold text-amber-300">需回调 -$${pts.toFixed(2)} (-${pct.toFixed(2)}%)</span>
            </div>
          `;
        }
      }

      const sideBadge = isLong
        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
        : 'bg-rose-500/20 text-rose-300 border-rose-500/40';

      const cardBorder = isSelected
        ? 'border-cyan-400 ring-1 ring-cyan-400/40 bg-gradient-to-b from-slate-900 to-slate-950 shadow-lg shadow-cyan-500/10'
        : 'border-slate-800 hover:border-slate-700 bg-slate-950/85 opacity-90 hover:opacity-100';

      const chartBadge = isSelected
        ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-cyan-500/20 text-cyan-300 border border-cyan-500/40">📍 图表显示中</span>`
        : `<span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-400 hover:text-white">点击同步图表</span>`;

      const reasonsHtml = (plan.reasons || [])
        .map(r => `<li class="flex items-start gap-1.5"><span class="text-sky-400 mt-0.5">•</span><span>${r}</span></li>`)
        .join('');

      return `
        <div data-plan-id="${plan.id}" class="plan-card p-3.5 rounded-xl border transition cursor-pointer space-y-2.5 ${cardBorder}">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-800 text-slate-200 border border-slate-700">${plan.tag}</span>
              <span class="px-2 py-0.5 rounded text-[11px] font-bold border ${sideBadge}">
                ${isLong ? '做多 LONG' : '做空 SHORT'}
              </span>
            </div>
            ${chartBadge}
          </div>

          <div class="flex items-center justify-between text-xs">
            <span class="font-bold text-white">${plan.title}</span>
            <div class="font-mono-num text-right shrink-0">
              <span class="text-[11px] text-slate-400">预估胜率 </span>
              <span class="text-sm font-bold text-cyan-300">${fmtWr(plan.estimated_win_rate)}</span>
            </div>
          </div>

          <div class="text-[11px] text-slate-300 bg-slate-900/90 px-2.5 py-1.5 rounded-lg border border-slate-800 flex items-center justify-between gap-2">
            <span class="truncate">依托：<strong class="text-white">${plan.setup_source}</strong></span>
            <span class="font-mono-num text-sky-400 shrink-0">盈亏比 1 : ${plan.rr_ratio}</span>
          </div>

          <div class="grid grid-cols-2 gap-2 text-xs font-mono-num">
            <div class="p-2 rounded-lg bg-cyan-950/30 border border-cyan-500/30">
              <div class="text-[10px] text-cyan-300">建议入场区间 (Entry)</div>
              <div class="font-bold text-white mt-0.5">$${plan.entry_low.toFixed(2)} - $${plan.entry_high.toFixed(2)}</div>
              <div class="text-[10px] text-slate-400 mt-0.5">最佳挂单(50%): $${plan.entry_optimal.toFixed(2)}</div>
            </div>

            <div class="p-2 rounded-lg bg-rose-950/30 border border-rose-500/30">
              <div class="text-[10px] text-rose-300">止损防守位 (Stop Loss)</div>
              <div class="font-bold text-rose-400 mt-0.5">$${plan.stop_loss.toFixed(2)}</div>
              <div class="text-[10px] text-slate-400 mt-0.5">单笔风险幅度: -${plan.risk_pct}%</div>
            </div>

            <div class="p-2 rounded-lg bg-emerald-950/25 border border-emerald-500/25">
              <div class="text-[10px] text-emerald-300">第一止盈 TP1 (1:1.5R)</div>
              <div class="font-bold text-emerald-400 mt-0.5">$${plan.tp1.toFixed(2)}</div>
              <div class="text-[10px] text-slate-400 mt-0.5">建议减仓 50% 推保本</div>
            </div>

            <div class="p-2 rounded-lg bg-emerald-950/35 border border-emerald-500/35">
              <div class="text-[10px] text-emerald-300">核心目标 TP2 (流动性池)</div>
              <div class="font-bold text-emerald-300 mt-0.5">$${plan.tp2.toFixed(2)}</div>
              <div class="text-[10px] text-slate-400 mt-0.5">延伸目标 TP3: $${plan.tp3.toFixed(2)}</div>
            </div>
          </div>

          <div class="flex items-center justify-between text-[11px] px-2 py-1 rounded bg-slate-900 text-slate-300 font-mono-num">
            <span>风控仓位 (按${isRangeRegime ? '0.85%' : '1.2%'}净值止损): <strong class="text-amber-300">≤ ${plan.suggested_pos_pct}%</strong></span>
            <span>情景概率权重: <strong class="text-slate-200">${plan.probability_weight}%</strong></span>
          </div>

          ${triggerBadgeHtml}

          <div class="text-[11px] text-amber-200/90 bg-amber-950/20 border border-amber-500/20 rounded-lg px-2.5 py-1.5 leading-relaxed">
            <strong>触发条件：</strong>${plan.trigger_condition}
          </div>

          <!-- 一键模拟下单动作栏 -->
          <div class="grid grid-cols-2 gap-2 pt-1">
            <button data-exec-plan="${plan.id}" data-exec-mode="LIMIT"
                    class="btn-exec-plan py-1.5 px-2.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[11px] font-semibold transition flex items-center justify-center gap-1">
              <span>⚡ 按计划限价模拟下单</span>
            </button>
            <button data-exec-plan="${plan.id}" data-exec-mode="MARKET"
                    class="btn-exec-plan py-1.5 px-2.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-[11px] font-semibold transition flex items-center justify-center gap-1">
              <span>🚀 现价立即市价跟单</span>
            </button>
          </div>

          ${isSelected ? `
            <div class="pt-1 border-t border-slate-800/80">
              <div class="text-[11px] font-semibold text-slate-300 mb-1">核心共振依据：</div>
              <ul class="space-y-1 text-[11px] text-slate-400 leading-relaxed">
                ${reasonsHtml}
              </ul>
            </div>
          ` : ''}
        </div>
      `;
    }).join('');

    container.innerHTML = `
      <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
        <div class="flex items-center justify-between text-xs gap-2">
          <span class="font-semibold text-slate-200 flex items-center gap-1.5">
            <span>多空演变概率评估</span>
            ${isRangeRegime ? '<span class="px-1.5 py-0.5 rounded text-[10px] font-medium bg-amber-500/15 text-amber-300 border border-amber-500/30">震荡·轻仓</span>' : ''}
          </span>
          <span class="text-[11px] text-slate-400 font-mono-num">多 ${probs.bullish}% · 震荡 ${probs.range}% · 空 ${probs.bearish}%</span>
        </div>
        <div class="w-full h-2.5 rounded-full overflow-hidden flex bg-slate-800">
          <div style="width: ${probs.bullish}%" class="bg-emerald-500 transition-all" title="多头概率 ${probs.bullish}%"></div>
          <div style="width: ${probs.range}%" class="bg-slate-500 transition-all" title="震荡洗盘 ${probs.range}%"></div>
          <div style="width: ${probs.bearish}%" class="bg-rose-500 transition-all" title="空头概率 ${probs.bearish}%"></div>
        </div>
        <div class="grid grid-cols-3 gap-1.5 pt-1 text-center font-mono-num text-[11px]">
          <div class="rounded-lg bg-emerald-950/40 border border-emerald-500/20 py-1 text-emerald-300">看涨 ${probs.bullish}%</div>
          <div class="rounded-lg bg-slate-900 border border-slate-700/60 py-1 text-slate-300">震荡 ${probs.range}%</div>
          <div class="rounded-lg bg-rose-950/40 border border-rose-500/20 py-1 text-rose-300">看跌 ${probs.bearish}%</div>
        </div>
      </div>

      ${momentumCardHtml}

      <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold text-slate-200">同周期历史回测胜率统计</span>
          <span class="text-[11px] font-mono-num px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
            期望值 ${fmtExp(bt.expectancy_r)}
          </span>
        </div>
        <div class="grid grid-cols-3 gap-2 text-center font-mono-num">
          <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">1:1.5R 综合胜率</div>
            <div class="text-sm font-bold text-white mt-0.5">${fmtWr(bt.overall_wr_15)}</div>
          </div>
          <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">iFVG 反转胜率</div>
            <div class="text-sm font-bold text-amber-400 mt-0.5">${fmtWr(bt.ifvg_wr_15)}</div>
          </div>
          <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">顺势 FVG 胜率</div>
            <div class="text-sm font-bold text-emerald-400 mt-0.5">${fmtWr(bt.fvg_wr_15)}</div>
          </div>
        </div>
        <div class="flex items-center justify-between text-[11px] text-slate-500">
          <span>${sampleNote}</span>
          <span class="font-mono-num">1:2R 胜率: ${fmtWr(bt.overall_wr_20)}</span>
        </div>
      </div>

      ${planCardsHtml}

      <div class="text-[10px] text-slate-500 text-center pb-1">
        * 以上模型基于 SMC 结构与历史样本量化测算，不构成投资建议，请严格执行止损。
      </div>
    `;

    container.querySelectorAll('.plan-card').forEach(cardEl => {
      cardEl.addEventListener('click', (e) => {
        if (e.target.closest('.btn-exec-plan')) return;
        state.selectedPlanId = cardEl.dataset.planId;
        renderSidePanel();
        drawChart();
      });
    });

    container.querySelectorAll('.btn-exec-plan').forEach(btn => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const planId = btn.dataset.execPlan;
        const mode = btn.dataset.execMode;
        const plan = plans.find(p => p.id === planId);
        if (!plan) return;
        const equity = state.paperAccount ? state.paperAccount.total_equity : 100000;
        const allocCash = equity * (plan.suggested_pos_pct / 100.0);
        const refPrice = mode === 'MARKET' ? d.latest_close : plan.entry_optimal;
        const autoQty = Math.max(1, Math.floor(allocCash / Math.max(refPrice, 1)));
        await submitPaperOrder({
          symbol: d.symbol,
          side: plan.side,
          order_type: mode,
          qty: autoQty,
          entry_price: plan.entry_optimal,
          stop_loss: plan.stop_loss,
          tp1: plan.tp1,
          tp2: plan.tp2,
          plan_tag: plan.tag,
          current_price: d.latest_close
        }, true);
      });
    });
    return;
  }

  if (state.activeTab === 'paper') {
    hintEl.textContent = '💼 内置 $100,000 模拟盘自动追踪止损/止盈，亦支持直连本地富途牛牛 FutuOpenD 模拟账户。';
    const acc = state.paperAccount || {
      initial_capital: 100000, cash: 100000, frozen_margin: 0, unrealized_pnl: 0,
      total_equity: 100000, total_pnl: 0, total_pnl_pct: 0, win_rate: 0, closed_count: 0,
      has_futu_sdk: false, positions: [], history: []
    };

    const activePlan = (d.trading_plan?.plans || []).find(p => p.id === state.selectedPlanId) || d.trading_plan?.primary_plan;
    const defaultEntry = activePlan ? activePlan.entry_optimal : d.latest_close;
    const defaultSl = activePlan ? activePlan.stop_loss : +(d.latest_close * 0.97).toFixed(2);
    const defaultTp1 = activePlan ? activePlan.tp1 : +(d.latest_close * 1.045).toFixed(2);
    const defaultTp2 = activePlan ? activePlan.tp2 : +(d.latest_close * 1.07).toFixed(2);
    const defaultSide = activePlan ? activePlan.side : 'LONG';

    const posHtml = acc.positions.length === 0
      ? `<div class="text-center py-4 text-xs text-slate-500 bg-slate-950/60 rounded-xl border border-slate-800/80">暂无模拟持仓或挂单，可在上方下单或从「交易计划」一键跟单</div>`
      : acc.positions.map(p => {
          const isLong = p.side === 'LONG';
          const isPending = p.status === 'PENDING';
          const pnlColor = p.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
          const pnlSign = p.unrealized_pnl >= 0 ? '+' : '';
          return `
            <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2 text-xs">
              <div class="flex items-center justify-between">
                <div class="flex items-center gap-1.5">
                  <span class="font-bold text-white font-mono-num">${p.symbol}</span>
                  <span class="px-1.5 py-0.5 rounded text-[10px] font-bold ${isLong ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'}">${isLong ? '做多' : '做空'} ${p.qty}股</span>
                  <span class="px-1.5 py-0.5 rounded text-[10px] ${isPending ? 'bg-amber-500/20 text-amber-300' : 'bg-sky-500/20 text-sky-300'}">${isPending ? '限价挂单中' : (p.tp1_hit ? '持仓中·已推保本' : '持仓中')}</span>
                </div>
                <button data-close-id="${p.id}" class="btn-close-pos px-2 py-0.5 rounded bg-slate-800 hover:bg-rose-600/80 text-slate-300 hover:text-white text-[11px] transition">
                  ${isPending ? '撤单' : '市价平仓'}
                </button>
              </div>
              <div class="grid grid-cols-3 gap-1.5 font-mono-num text-[11px] bg-slate-900/90 p-2 rounded-lg">
                <div><span class="text-slate-400 block text-[10px]">${isPending ? '委托价' : '均价'}</span>$${p.entry_price.toFixed(2)}</div>
                <div><span class="text-slate-400 block text-[10px]">最新价</span>$${p.current_price.toFixed(2)}</div>
                <div class="text-right"><span class="text-slate-400 block text-[10px]">浮动盈亏</span><span class="font-bold ${pnlColor}">${isPending ? '--' : `${pnlSign}$${p.unrealized_pnl.toFixed(2)} (${pnlSign}${p.unrealized_pct}%)`}</span></div>
              </div>
              <div class="flex items-center justify-between text-[10px] font-mono-num text-slate-400">
                <span>SL: <strong class="text-rose-400">$${p.stop_loss.toFixed(2)}</strong></span>
                <span>TP1: <strong class="text-emerald-400">$${p.tp1.toFixed(2)}</strong></span>
                <span>TP2: <strong class="text-emerald-300">$${p.tp2.toFixed(2)}</strong></span>
              </div>
            </div>
          `;
        }).join('');

    const histHtml = acc.history.length === 0
      ? `<div class="text-center py-3 text-[11px] text-slate-500">暂无已平仓历史记录</div>`
      : acc.history.slice(0, 8).map(h => {
          const win = h.pnl >= 0;
          return `
            <div class="p-2.5 rounded-lg bg-slate-950/70 border border-slate-800/80 flex items-center justify-between text-[11px] font-mono-num">
              <div>
                <span class="font-bold text-slate-200">${h.symbol}</span>
                <span class="${h.side === 'LONG' ? 'text-emerald-400' : 'text-rose-400'} ml-1">${h.side}</span>
                <span class="text-slate-500 ml-1">${h.qty}股 · ${h.reason}</span>
                <div class="text-[10px] text-slate-500">$${h.entry_price.toFixed(2)} → $${h.exit_price.toFixed(2)}</div>
              </div>
              <div class="text-right">
                <div class="font-bold ${win ? 'text-emerald-400' : 'text-rose-400'}">${win ? '+' : ''}$${h.pnl.toFixed(2)}</div>
                <div class="text-[10px] text-slate-500">${h.closed_at.slice(5, 16)}</div>
              </div>
            </div>
          `;
        }).join('');

    const eqColor = acc.total_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const eqSign = acc.total_pnl >= 0 ? '+' : '';

    container.innerHTML = `
      <div class="p-3 rounded-xl bg-gradient-to-br from-slate-900 to-slate-950 border border-slate-800 space-y-2">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold text-slate-200">美股模拟盘总资产 (USD)</span>
          <button id="btnResetPaper" class="text-[11px] text-slate-400 hover:text-rose-400 underline">重置资金</button>
        </div>
        <div class="flex items-baseline justify-between font-mono-num">
          <span class="text-xl font-bold text-white">$${acc.total_equity.toLocaleString('en-US', {minimumFractionDigits: 2})}</span>
          <span class="text-xs font-bold ${eqColor}">${eqSign}$${acc.total_pnl.toFixed(2)} (${eqSign}${acc.total_pnl_pct}%)</span>
        </div>
        <div class="grid grid-cols-3 gap-1.5 pt-1 text-[11px] font-mono-num text-center">
          <div class="p-1.5 rounded bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">可用资金</div>
            <div class="text-slate-200 font-semibold">$${acc.cash.toLocaleString('en-US', {maximumFractionDigits: 0})}</div>
          </div>
          <div class="p-1.5 rounded bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">占用保证金</div>
            <div class="text-slate-200 font-semibold">$${acc.frozen_margin.toLocaleString('en-US', {maximumFractionDigits: 0})}</div>
          </div>
          <div class="p-1.5 rounded bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400">实战胜率</div>
            <div class="text-cyan-300 font-semibold">${acc.win_rate}% (${acc.closed_count}笔)</div>
          </div>
        </div>
      </div>

      <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2 text-xs">
        <div class="flex items-center justify-between">
          <span class="font-semibold text-slate-200">模拟委托下单 (${d.symbol})</span>
          <span class="text-[10px] px-2 py-0.5 rounded ${acc.has_futu_sdk ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30' : 'bg-slate-800 text-slate-400'}">
            ${acc.has_futu_sdk ? '富途 OpenD SDK 已就绪' : '本地模拟撮合引擎'}
          </span>
        </div>
        <div class="grid grid-cols-2 gap-2">
          <div>
            <label class="text-[10px] text-slate-400 block mb-0.5">交易方向</label>
            <select id="paperSide" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white">
              <option value="LONG" ${defaultSide === 'LONG' ? 'selected' : ''}>做多 (BUY / LONG)</option>
              <option value="SHORT" ${defaultSide === 'SHORT' ? 'selected' : ''}>做空 (SELL / SHORT)</option>
            </select>
          </div>
          <div>
            <label class="text-[10px] text-slate-400 block mb-0.5">委托类型</label>
            <select id="paperType" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white">
              <option value="LIMIT">限价条件单 (Limit)</option>
              <option value="MARKET">市价立即成交 (Market)</option>
            </select>
          </div>
        </div>
        <div class="grid grid-cols-2 gap-2 font-mono-num">
          <div>
            <label class="text-[10px] text-slate-400 block mb-0.5">委托价格 ($)</label>
            <input id="paperPrice" type="number" step="0.01" value="${defaultEntry}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white" />
          </div>
          <div>
            <label class="text-[10px] text-slate-400 block mb-0.5">委托股数 (Qty)</label>
            <input id="paperQty" type="number" step="1" min="1" value="25" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white" />
          </div>
        </div>
        <div class="grid grid-cols-3 gap-1.5 font-mono-num">
          <div>
            <label class="text-[10px] text-rose-400 block mb-0.5">止损 SL</label>
            <input id="paperSl" type="number" step="0.01" value="${defaultSl}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white" />
          </div>
          <div>
            <label class="text-[10px] text-emerald-400 block mb-0.5">止盈 TP1</label>
            <input id="paperTp1" type="number" step="0.01" value="${defaultTp1}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white" />
          </div>
          <div>
            <label class="text-[10px] text-emerald-300 block mb-0.5">目标 TP2</label>
            <input id="paperTp2" type="number" step="0.01" value="${defaultTp2}" class="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-xs text-white" />
          </div>
        </div>
        <div class="grid grid-cols-2 gap-2 pt-1">
          <button id="btnSubmitLocalPaper" class="py-1.5 rounded-lg bg-sky-600 hover:bg-sky-500 text-white font-semibold transition">
            提交本地模拟单
          </button>
          <button id="btnPushFutu" class="py-1.5 rounded-lg bg-amber-600/90 hover:bg-amber-500 text-white font-semibold transition" title="需本地启动富途牛牛 FutuOpenD (11111端口)">
            推送富途模拟盘
          </button>
        </div>
      </div>

      <div class="space-y-2">
        <div class="text-xs font-semibold text-slate-300">当前持仓与条件挂单 (${acc.positions.length})</div>
        ${posHtml}
      </div>

      <div class="space-y-1.5 pt-1">
        <div class="text-xs font-semibold text-slate-300">近期模拟成交账单</div>
        ${histHtml}
      </div>
    `;

    document.getElementById('btnSubmitLocalPaper').addEventListener('click', async () => {
      await submitPaperOrder({
        symbol: d.symbol,
        side: document.getElementById('paperSide').value,
        order_type: document.getElementById('paperType').value,
        qty: parseInt(document.getElementById('paperQty').value, 10) || 10,
        entry_price: parseFloat(document.getElementById('paperPrice').value) || d.latest_close,
        stop_loss: parseFloat(document.getElementById('paperSl').value) || 0,
        tp1: parseFloat(document.getElementById('paperTp1').value) || 0,
        tp2: parseFloat(document.getElementById('paperTp2').value) || 0,
        plan_tag: '自定义模拟单',
        current_price: d.latest_close
      }, false);
    });

    document.getElementById('btnPushFutu').addEventListener('click', async () => {
      try {
        const resp = await fetch('/api/futu/order', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            symbol: d.symbol,
            side: document.getElementById('paperSide').value,
            qty: parseInt(document.getElementById('paperQty').value, 10) || 10,
            entry_price: parseFloat(document.getElementById('paperPrice').value) || d.latest_close
          })
        });
        const res = await resp.json();
        if (res.ok) {
          showToast(`已成功推送至富途模拟盘！订单号: ${res.futu_order_id}`, 'success');
        } else {
          showToast(res.error, 'warning');
        }
      } catch (err) {
        showToast(`富途推单异常: ${err.message}`, 'error');
      }
    });

    document.getElementById('btnResetPaper').addEventListener('click', async () => {
      const resp = await fetch('/api/paper/reset', { method: 'POST' });
      const res = await resp.json();
      if (res.ok) {
        state.paperAccount = res.account;
        updateSummaryCards();
        renderSidePanel();
        showToast('模拟账户已重置为 $100,000.00', 'info');
      }
    });

    container.querySelectorAll('.btn-close-pos').forEach(btn => {
      btn.addEventListener('click', async () => {
        const posId = btn.dataset.closeId;
        const resp = await fetch('/api/paper/close', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id: posId, current_price: d.latest_close })
        });
        const res = await resp.json();
        if (res.ok) {
          state.paperAccount = res.account;
          updateSummaryCards();
          renderSidePanel();
          showToast('模拟仓位已平仓结算', 'success');
        }
      });
    });
    return;
  }

  hintEl.textContent = '💡 点击下方任意卡片，左侧图表将自动定位并高亮该区域。';

  if (state.activeTab === 'zones') {
    const activeIfvgs = d.fvgs.filter(f => f.is_inverted && !f.ifvg_mitigated).reverse();
    const activeFvgs = d.fvgs.filter(f => !f.is_inverted && !f.mitigated).reverse();
    const combined = [
      ...activeIfvgs.map(z => ({ ...z, kind: 'iFVG' })),
      ...activeFvgs.map(z => ({ ...z, kind: 'FVG' }))
    ];

    if (combined.length === 0) {
      container.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">当前周期下暂无未回补的有效 FVG 或 iFVG</div>`;
      return;
    }

    combined.forEach(z => {
      const isIfvg = z.kind === 'iFVG';
      const dir = isIfvg ? z.ifvg_direction : z.direction;
      const isBull = dir === 'BULLISH';
      const distPct = ((z.mid - d.latest_close) / d.latest_close * 100).toFixed(2);
      const distSign = distPct >= 0 ? '+' : '';

      const badgeClass = isIfvg
        ? (isBull ? 'bg-sky-500/15 text-sky-400 border-sky-500/30' : 'bg-amber-500/15 text-amber-400 border-amber-500/30')
        : (isBull ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30' : 'bg-rose-500/15 text-rose-400 border-rose-500/30');

      const card = document.createElement('div');
      card.className = `p-3 rounded-xl border transition cursor-pointer ${
        state.highlightZoneId === z.id
          ? 'bg-slate-800 border-sky-500'
          : 'bg-slate-950/80 border-slate-800/90 hover:border-slate-700'
      }`;
      card.innerHTML = `
        <div class="flex items-center justify-between mb-1.5">
          <div class="flex items-center gap-1.5">
            <span class="px-2 py-0.5 rounded text-[11px] font-bold border ${badgeClass}">
              ${z.kind} #${z.id} · ${isBull ? '看涨支撑' : '看跌阻力'}
            </span>
          </div>
          <span class="text-[11px] font-mono-num text-slate-400">距现价 ${distSign}${distPct}%</span>
        </div>
        <div class="flex items-center justify-between text-xs font-mono-num text-slate-200">
          <span>区间: $${z.bottom.toFixed(2)} - $${z.top.toFixed(2)}</span>
          <span class="text-slate-400">50%中轴: $${z.mid.toFixed(2)}</span>
        </div>
        <div class="mt-1 flex items-center justify-between text-[11px] text-slate-500 gap-2">
          <span>${isIfvg ? `反转时间: ${z.inverted_time}` : `形成时间: ${z.time}`}</span>
          <span class="font-mono-num text-[10px] ${z.is_strong ? 'text-cyan-400' : 'text-slate-500'}">
            ${isIfvg
              ? `回测 ${Math.round((z.ifvg_fill_ratio || 0) * 100)}%`
              : `${z.ce_filled ? '已过CE' : `回补 ${Math.round((z.fill_ratio || 0) * 100)}%`}${z.is_strong ? ' · 强位移' : ''}`}
          </span>
        </div>
      `;
      card.addEventListener('click', () => {
        state.highlightZoneId = z.id;
        focusChartOnIndex(isIfvg ? z.inverted_index : z.created_index);
        renderSidePanel();
      });
      container.appendChild(card);
    });
  } else if (state.activeTab === 'structures') {
    const list = [...d.structures].reverse();
    if (list.length === 0) {
      container.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">暂无结构突破信号</div>`;
      return;
    }
    list.forEach(st => {
      const isBull = st.direction === 'BULLISH';
      const isChoch = st.type === 'CHoCH';
      const card = document.createElement('div');
      card.className = `p-3 rounded-xl border transition cursor-pointer ${
        state.highlightStructIdx === st.index
          ? 'bg-slate-800 border-sky-500'
          : 'bg-slate-950/80 border-slate-800/90 hover:border-slate-700'
      }`;
      card.innerHTML = `
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <span class="px-2 py-0.5 rounded text-[11px] font-bold ${
              isChoch
                ? 'bg-purple-500/20 text-purple-300 border border-purple-500/40'
                : 'bg-slate-800 text-slate-200 border border-slate-700'
            }">${st.type}</span>
            <span class="text-xs font-semibold ${isBull ? 'text-emerald-400' : 'text-rose-400'}">
              ${isBull ? '多头突破' : '空头跌破'}
            </span>
          </div>
          <span class="text-xs font-bold font-mono-num text-white">$${st.broken_price.toFixed(2)}</span>
        </div>
        <div class="mt-1.5 text-[11px] text-slate-500 font-mono-num">${st.time}</div>
      `;
      card.addEventListener('click', () => {
        state.highlightStructIdx = st.index;
        focusChartOnIndex(st.index);
        renderSidePanel();
      });
      container.appendChild(card);
    });
  } else {
    const list = [...d.swings].reverse();
    list.forEach(sw => {
      const isHigh = sw.type === 'HIGH';
      const card = document.createElement('div');
      card.className = 'p-2.5 rounded-xl bg-slate-950/80 border border-slate-800/90 hover:border-slate-700 transition cursor-pointer flex items-center justify-between';
      card.innerHTML = `
        <div>
          <span class="text-xs font-bold ${isHigh ? 'text-rose-400' : 'text-emerald-400'}">
            ${isHigh ? 'Swing High 波段高点' : 'Swing Low 波段低点'}
          </span>
          <div class="text-[11px] text-slate-500 font-mono-num mt-0.5">${sw.time}</div>
        </div>
        <div class="text-right font-mono-num">
          <div class="text-xs font-bold text-white">$${sw.price.toFixed(2)}</div>
          <div class="text-[10px] ${sw.broken ? 'text-slate-500' : 'text-sky-400'}">${sw.broken ? '已被突破' : '未突破'}</div>
        </div>
      `;
      card.addEventListener('click', () => focusChartOnIndex(sw.index));
      container.appendChild(card);
    });
  }
}

function drawChart() {
  const canvas = document.getElementById('smcCanvas');
  const wrapper = document.getElementById('canvasWrapper');
  if (!canvas || !wrapper || !state.data) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = wrapper.getBoundingClientRect();
  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);

  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const W = rect.width;
  const H = rect.height;
  const padLeft = 14;
  const padRight = 68;
  const padTop = 18;
  const padBottom = 28;
  const plotW = W - padLeft - padRight;
  const plotH = H - padTop - padBottom;

  ctx.fillStyle = '#0b1120';
  ctx.fillRect(0, 0, W, H);

  const candles = state.data.candles;
  if (!candles.length) return;

  const startIdx = Math.max(0, Math.min(candles.length - 1, Math.floor(state.viewStart)));
  const endIdx = Math.min(candles.length - 1, startIdx + Math.floor(state.viewCount) - 1);
  const visibleCount = Math.max(1, endIdx - startIdx + 1);

  let minP = Infinity;
  let maxP = -Infinity;
  for (let i = startIdx; i <= endIdx; i++) {
    if (candles[i].low < minP) minP = candles[i].low;
    if (candles[i].high > maxP) maxP = candles[i].high;
  }
  const priceSpan = Math.max(maxP - minP, 1e-4);
  minP -= priceSpan * 0.08;
  maxP += priceSpan * 0.08;

  const idxToX = (idx) => padLeft + ((idx - startIdx + 0.5) / visibleCount) * plotW;
  const priceToY = (p) => padTop + ((maxP - p) / (maxP - minP)) * plotH;
  const yToPrice = (y) => maxP - ((y - padTop) / plotH) * (maxP - minP);

  // 1. 网格线与右侧价格刻度
  ctx.strokeStyle = '#1e293b';
  ctx.lineWidth = 1;
  ctx.font = '11px "JetBrains Mono", monospace';
  ctx.fillStyle = '#64748b';
  ctx.textAlign = 'left';

  const gridRows = 6;
  for (let r = 0; r <= gridRows; r++) {
    const y = padTop + (r / gridRows) * plotH;
    const pVal = yToPrice(y);
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(W - padRight, y);
    ctx.stroke();
    ctx.fillText(pVal.toFixed(2), W - padRight + 6, y + 4);
  }

  // 2. 绘制活跃 Order Block 与未扫荡 EQH/EQL 流动性线
  const chkObLiq = document.getElementById('chkObLiq');
  if (chkObLiq && chkObLiq.checked) {
    (state.data.order_blocks || []).forEach(ob => {
      if (ob.invalidated) return;
      const zStart = Math.max(startIdx, ob.created_index);
      const zEnd = Math.min(endIdx, ob.end_index ?? (candles.length - 1));
      if (zEnd < zStart) return;
      const x1 = idxToX(zStart) - (plotW / visibleCount) * 0.35;
      const x2 = idxToX(zEnd) + (plotW / visibleCount) * 0.35;
      const yTop = priceToY(ob.top);
      const yBot = priceToY(ob.bottom);
      const isBull = ob.direction === 'BULLISH';
      ctx.save();
      ctx.fillStyle = isBull ? 'rgba(20, 184, 166, 0.10)' : 'rgba(249, 115, 22, 0.10)';
      ctx.fillRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));
      ctx.setLineDash([2, 3]);
      ctx.strokeStyle = isBull ? 'rgba(45, 212, 191, 0.45)' : 'rgba(251, 146, 60, 0.45)';
      ctx.lineWidth = 0.9;
      ctx.strokeRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));
      ctx.fillStyle = isBull ? '#5eead4' : '#fdba74';
      ctx.font = '9px "JetBrains Mono", monospace';
      ctx.fillText(`OB #${ob.id}`, x1 + 3, yTop + 10);
      ctx.restore();
    });

    (state.data.liquidity_levels || []).forEach(lv => {
      if (lv.swept) return;
      if (lv.price < minP || lv.price > maxP) return;
      const x1 = idxToX(Math.max(startIdx, lv.first_index));
      const x2 = W - padRight;
      const y = priceToY(lv.price);
      const c = lv.kind === 'EQH' ? '#f59e0b' : '#38bdf8';
      ctx.save();
      ctx.setLineDash([2, 4]);
      ctx.strokeStyle = c;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x1, y);
      ctx.lineTo(x2, y);
      ctx.stroke();
      ctx.fillStyle = c;
      ctx.font = 'bold 9px "JetBrains Mono", monospace';
      ctx.textAlign = 'right';
      ctx.fillText(`${lv.kind} $${lv.price.toFixed(2)}`, x2 - 4, lv.kind === 'EQH' ? y - 3 : y + 10);
      ctx.restore();
    });
  }

  // 2.5 绘制 FVG 与 iFVG 区域
  const showActiveFvg = document.getElementById('chkActiveFvg').checked;
  const showIfvg = document.getElementById('chkIfvg').checked;
  const showMitigated = document.getElementById('chkMitigated').checked;

  state.data.fvgs.forEach(f => {
    const isHighlighted = state.highlightZoneId === f.id;

    const isFvgAlive = !f.is_inverted && !f.mitigated;
    if ((isFvgAlive && showActiveFvg) || (!isFvgAlive && showMitigated)) {
      const zStart = Math.max(startIdx, f.created_index);
      const zEnd = Math.min(endIdx, f.fvg_end_index);
      if (zEnd >= zStart) {
        const x1 = idxToX(zStart) - (plotW / visibleCount) * 0.35;
        const x2 = idxToX(zEnd) + (plotW / visibleCount) * 0.35;
        const yTop = priceToY(f.top);
        const yBot = priceToY(f.bottom);
        const isBull = f.direction === 'BULLISH';

        ctx.fillStyle = isBull
          ? (isFvgAlive ? 'rgba(16, 185, 129, 0.20)' : 'rgba(16, 185, 129, 0.06)')
          : (isFvgAlive ? 'rgba(244, 63, 94, 0.20)' : 'rgba(244, 63, 94, 0.06)');
        ctx.fillRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

        if (isFvgAlive || isHighlighted) {
          ctx.strokeStyle = isHighlighted ? '#38bdf8' : (isBull ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)');
          ctx.lineWidth = isHighlighted ? 1.8 : 0.9;
          ctx.strokeRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

          ctx.fillStyle = isBull ? '#34d399' : '#fb7185';
          ctx.font = '10px "JetBrains Mono", monospace';
          const fillPct = Math.round((f.fill_ratio || 0) * 100);
          const fvgTag = f.ce_filled ? `FVG #${f.id} (CE)` : (fillPct > 0 ? `FVG #${f.id} · ${fillPct}%` : `FVG #${f.id}`);
          ctx.fillText(fvgTag, x1 + 4, (yTop + yBot) / 2 + 3);
        }
      }
    }

    if (f.is_inverted && f.inverted_index !== null) {
      const isIfvgAlive = !f.ifvg_mitigated && !f.ifvg_invalidated;
      if ((isIfvgAlive && showIfvg) || (!isIfvgAlive && showMitigated)) {
        const zStart = Math.max(startIdx, f.inverted_index);
        const zEnd = Math.min(endIdx, f.ifvg_end_index);
        if (zEnd >= zStart) {
          const x1 = idxToX(zStart) - (plotW / visibleCount) * 0.35;
          const x2 = idxToX(zEnd) + (plotW / visibleCount) * 0.35;
          const yTop = priceToY(f.top);
          const yBot = priceToY(f.bottom);
          const isBull = f.ifvg_direction === 'BULLISH';

          ctx.fillStyle = isBull
            ? (isIfvgAlive ? 'rgba(56, 189, 248, 0.22)' : 'rgba(56, 189, 248, 0.07)')
            : (isIfvgAlive ? 'rgba(245, 158, 11, 0.22)' : 'rgba(245, 158, 11, 0.07)');
          ctx.fillRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

          if (isIfvgAlive || isHighlighted) {
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = isHighlighted ? '#ffffff' : (isBull ? '#38bdf8' : '#fbbf24');
            ctx.lineWidth = isHighlighted ? 2.0 : 1.1;
            ctx.strokeRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));
            ctx.restore();

            ctx.fillStyle = isBull ? '#7dd3fc' : '#fcd34d';
            ctx.font = 'bold 10px "JetBrains Mono", monospace';
            ctx.fillText(`iFVG #${f.id}`, x1 + 4, (yTop + yBot) / 2 + 3);
          }
        }
      }
    }
  });

  // 3. 绘制 BOS / CHoCH 结构突破线
  if (document.getElementById('chkStructure').checked) {
    state.data.structures.forEach(st => {
      if (st.index >= startIdx && st.swing_index <= endIdx) {
        const x1 = idxToX(Math.max(startIdx, st.swing_index));
        const x2 = idxToX(Math.min(endIdx, st.index));
        const y = priceToY(st.broken_price);
        const isBull = st.direction === 'BULLISH';
        const isHi = state.highlightStructIdx === st.index;

        ctx.save();
        if (st.type === 'BOS') ctx.setLineDash([5, 4]);
        ctx.strokeStyle = isHi ? '#ffffff' : (isBull ? '#38bdf8' : '#fb7185');
        ctx.lineWidth = isHi ? 2.2 : 1.3;
        ctx.beginPath();
        ctx.moveTo(x1, y);
        ctx.lineTo(x2, y);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = isBull ? '#38bdf8' : '#fb7185';
        ctx.font = 'bold 10px "JetBrains Mono", monospace';
        ctx.textAlign = 'center';
        ctx.fillText(st.type, (x1 + x2) / 2, isBull ? y - 4 : y + 11);
        ctx.textAlign = 'left';
      }
    });
  }

  // 4. 绘制 K 线蜡烛图
  const barWidth = Math.max(2, (plotW / visibleCount) * 0.66);
  for (let i = startIdx; i <= endIdx; i++) {
    const c = candles[i];
    const x = idxToX(i);
    const yHigh = priceToY(c.high);
    const yLow = priceToY(c.low);
    const yOpen = priceToY(c.open);
    const yClose = priceToY(c.close);
    const isUp = c.close >= c.open;
    const color = isUp ? '#10b981' : '#ef4444';

    ctx.strokeStyle = color;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(x, yHigh);
    ctx.lineTo(x, yLow);
    ctx.stroke();

    const bodyTop = Math.min(yOpen, yClose);
    const bodyH = Math.max(1.5, Math.abs(yClose - yOpen));
    ctx.fillStyle = color;
    ctx.fillRect(x - barWidth / 2, bodyTop, barWidth, bodyH);
  }

  // 5. 绘制 Swing High / Low 圆点标记
  if (document.getElementById('chkSwings').checked) {
    state.data.swings.forEach(sw => {
      if (sw.index >= startIdx && sw.index <= endIdx) {
        const x = idxToX(sw.index);
        const isHigh = sw.type === 'HIGH';
        const y = priceToY(sw.price) + (isHigh ? -6 : 6);
        ctx.fillStyle = isHigh ? '#f43f5e' : '#10b981';
        ctx.beginPath();
        ctx.arc(x, y, 2.6, 0, Math.PI * 2);
        ctx.fill();
      }
    });
  }

  // 5.5 绘制 Liquidity Sweep 假突破猎杀标记
  const chkSweeps = document.getElementById('chkSweeps');
  if (chkSweeps && chkSweeps.checked) {
    (state.data.sweeps || []).forEach(sw => {
      if (sw.index < startIdx || sw.index > endIdx) return;
      const c = candles[sw.index];
      const x = idxToX(sw.index);
      const isBull = sw.direction === 'BULLISH';
      const y = isBull ? priceToY(c.low) + 12 : priceToY(c.high) - 12;
      ctx.save();
      ctx.fillStyle = isBull ? '#22d3ee' : '#facc15';
      ctx.beginPath();
      if (isBull) {
        ctx.moveTo(x, y - 5);
        ctx.lineTo(x - 4, y + 3);
        ctx.lineTo(x + 4, y + 3);
      } else {
        ctx.moveTo(x, y + 5);
        ctx.lineTo(x - 4, y - 3);
        ctx.lineTo(x + 4, y - 3);
      }
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    });
  }

  // 6. 绘制底部时间轴刻度
  ctx.fillStyle = '#64748b';
  ctx.font = '10px "JetBrains Mono", monospace';
  ctx.textAlign = 'center';
  const timeStep = Math.max(1, Math.floor(visibleCount / 7));
  for (let i = startIdx; i <= endIdx; i += timeStep) {
    const x = idxToX(i);
    ctx.fillText(candles[i].time, x, H - 9);
  }

  // 7. 绘制最新收盘价虚线标签
  const lastC = candles[candles.length - 1];
  if (lastC.close >= minP && lastC.close <= maxP) {
    const yLast = priceToY(lastC.close);
    ctx.save();
    ctx.setLineDash([2, 2]);
    ctx.strokeStyle = '#94a3b8';
    ctx.beginPath();
    ctx.moveTo(padLeft, yLast);
    ctx.lineTo(W - padRight, yLast);
    ctx.stroke();
    ctx.restore();

    ctx.fillStyle = '#0284c7';
    ctx.fillRect(W - padRight + 2, yLast - 9, padRight - 4, 18);
    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 10px "JetBrains Mono", monospace';
    ctx.textAlign = 'left';
    ctx.fillText(lastC.close.toFixed(2), W - padRight + 6, yLast + 3.5);
  }

  // 8. 绘制当前选中交易计划的辅助线 (Entry 区间 / Stop Loss / TP1 / TP2)
  const chkPlan = document.getElementById('chkTradePlan');
  if (chkPlan && chkPlan.checked && state.data.trading_plan) {
    const tp = state.data.trading_plan;
    const plan = (tp.plans || []).find(p => p.id === state.selectedPlanId) || tp.primary_plan;
    if (plan) {
      const planStartX = Math.max(padLeft, W - padRight - plotW * 0.45);
      const planEndX = W - padRight;
      const shortTag = plan.tag.split('·')[0].trim();

      const yEntryTop = priceToY(plan.entry_high);
      const yEntryBot = priceToY(plan.entry_low);
      if (yEntryBot >= padTop && yEntryTop <= H - padBottom) {
        ctx.fillStyle = plan.side === 'LONG'
          ? 'rgba(34, 211, 238, 0.14)'
          : 'rgba(251, 191, 36, 0.14)';
        ctx.fillRect(planStartX, yEntryTop, planEndX - planStartX, Math.max(2, yEntryBot - yEntryTop));
      }

      const drawPlanLine = (price, color, label) => {
        if (price < minP || price > maxP) return;
        const y = priceToY(price);
        ctx.save();
        ctx.setLineDash([4, 3]);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(planStartX, y);
        ctx.lineTo(planEndX, y);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = color;
        ctx.font = 'bold 10px "JetBrains Mono", monospace';
        ctx.textAlign = 'right';
        ctx.fillText(`[${shortTag}] ${label} $${price.toFixed(2)}`, planEndX - 4, y - 3);
        ctx.textAlign = 'left';
      };

      drawPlanLine(plan.entry_optimal, '#22d3ee', 'ENTRY');
      drawPlanLine(plan.stop_loss, '#fb7185', 'SL');
      drawPlanLine(plan.tp1, '#34d399', 'TP1');
      drawPlanLine(plan.tp2, '#10b981', 'TP2');

      const dr = state.data.dealing_range;
      if (dr && dr.equilibrium >= minP && dr.equilibrium <= maxP) {
        const yEq = priceToY(dr.equilibrium);
        ctx.save();
        ctx.setLineDash([6, 4]);
        ctx.strokeStyle = 'rgba(148, 163, 184, 0.35)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(padLeft, yEq);
        ctx.lineTo(planEndX, yEq);
        ctx.stroke();
        ctx.fillStyle = '#94a3b8';
        ctx.font = '9px "JetBrains Mono", monospace';
        ctx.fillText(`0.5 EQ $${dr.equilibrium.toFixed(2)}`, padLeft + 4, yEq - 3);
        ctx.restore();
      }
    }
  }

  // 9. 绘制十字光标与悬浮读数
  if (state.mouseX !== null && state.mouseY !== null &&
      state.mouseX >= padLeft && state.mouseX <= W - padRight &&
      state.mouseY >= padTop && state.mouseY <= H - padBottom) {

    const relRatio = (state.mouseX - padLeft) / plotW;
    const hovered = Math.max(startIdx, Math.min(endIdx, startIdx + Math.floor(relRatio * visibleCount)));
    const snapX = idxToX(hovered);

    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.45)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(snapX, padTop);
    ctx.lineTo(snapX, H - padBottom);
    ctx.moveTo(padLeft, state.mouseY);
    ctx.lineTo(W - padRight, state.mouseY);
    ctx.stroke();
    ctx.restore();

    const cursorPrice = yToPrice(state.mouseY);
    ctx.fillStyle = '#334155';
    ctx.fillRect(W - padRight + 2, state.mouseY - 9, padRight - 4, 18);
    ctx.fillStyle = '#f8fafc';
    ctx.font = '10px "JetBrains Mono", monospace';
    ctx.textAlign = 'left';
    ctx.fillText(cursorPrice.toFixed(2), W - padRight + 6, state.mouseY + 3.5);

    const hc = candles[hovered];
    const hcColor = hc.close >= hc.open ? 'text-emerald-400' : 'text-rose-400';
    document.getElementById('hudOhlc').innerHTML =
      `<span>${hc.time}</span> · ` +
      `O:<span class="${hcColor}">${hc.open.toFixed(2)}</span> ` +
      `H:<span class="${hcColor}">${hc.high.toFixed(2)}</span> ` +
      `L:<span class="${hcColor}">${hc.low.toFixed(2)}</span> ` +
      `C:<span class="${hcColor}">${hc.close.toFixed(2)}</span>`;
  }
}

document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.tf-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tf-btn').forEach(b => {
        b.className = 'tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition';
      });
      btn.className = 'tf-btn px-2.5 py-1 text-xs font-semibold rounded-lg bg-sky-600 text-white shadow';
      state.interval = btn.dataset.tf;
      if (TIMEFRAME_DEFAULT_FVG[state.interval] !== undefined) {
        document.getElementById('inputMinFvg').value = TIMEFRAME_DEFAULT_FVG[state.interval].toFixed(2);
      }
      fetchAnalysis();
    });
  });

  renderWatchlist();

  document.getElementById('inputSymbol').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') fetchAnalysis();
  });
  document.getElementById('btnAnalyze').addEventListener('click', fetchAnalysis);
  document.getElementById('btnSavePng').addEventListener('click', saveHighResPng);

  ['chkStructure', 'chkActiveFvg', 'chkIfvg', 'chkMitigated', 'chkSwings', 'chkObLiq', 'chkSweeps', 'chkTradePlan'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('change', drawChart);
  });

  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach(b => {
        b.className = 'tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition';
      });
      btn.className = 'tab-btn py-1.5 rounded-lg bg-sky-600 text-white shadow transition';
      state.activeTab = btn.dataset.tab;
      renderSidePanel();
    });
  });

  document.getElementById('btnZoomIn').addEventListener('click', () => {
    if (!state.data) return;
    const nextCount = Math.max(20, Math.floor(state.viewCount * 0.78));
    state.viewStart = Math.min(state.data.candles.length - nextCount, state.viewStart + (state.viewCount - nextCount));
    state.viewCount = nextCount;
    drawChart();
  });

  document.getElementById('btnZoomOut').addEventListener('click', () => {
    if (!state.data) return;
    const total = state.data.candles.length;
    const nextCount = Math.min(total, Math.ceil(state.viewCount * 1.28));
    state.viewStart = Math.max(0, state.viewStart - (nextCount - state.viewCount));
    state.viewCount = nextCount;
    drawChart();
  });

  document.getElementById('btnResetView').addEventListener('click', () => {
    if (!state.data) return;
    const total = state.data.candles.length;
    state.viewCount = Math.min(total, 95);
    state.viewStart = Math.max(0, total - state.viewCount);
    state.highlightZoneId = null;
    state.highlightStructIdx = null;
    drawChart();
    renderSidePanel();
  });

  const canvas = document.getElementById('smcCanvas');
  canvas.addEventListener('mousemove', (e) => {
    const rect = canvas.getBoundingClientRect();
    state.mouseX = e.clientX - rect.left;
    state.mouseY = e.clientY - rect.top;

    if (state.isDragging && state.data) {
      const dx = e.clientX - state.dragStartX;
      const candlesPerPx = state.viewCount / Math.max(100, rect.width - 80);
      const shift = Math.round(-dx * candlesPerPx);
      const total = state.data.candles.length;
      state.viewStart = Math.max(0, Math.min(total - state.viewCount, state.dragStartViewStart + shift));
    }
    drawChart();
  });

  canvas.addEventListener('mousedown', (e) => {
    state.isDragging = true;
    state.dragStartX = e.clientX;
    state.dragStartViewStart = state.viewStart;
  });

  window.addEventListener('mouseup', () => {
    state.isDragging = false;
  });

  canvas.addEventListener('mouseleave', () => {
    state.mouseX = null;
    state.mouseY = null;
    drawChart();
  });

  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    if (!state.data) return;
    const total = state.data.candles.length;
    const factor = e.deltaY > 0 ? 1.15 : 0.85;
    const nextCount = Math.max(18, Math.min(total, Math.round(state.viewCount * factor)));
    const delta = state.viewCount - nextCount;
    state.viewStart = Math.max(0, Math.min(total - nextCount, state.viewStart + Math.floor(delta * 0.7)));
    state.viewCount = nextCount;
    drawChart();
  }, { passive: false });

  window.addEventListener('resize', drawChart);

  fetchAnalysis();
  setInterval(fetchRealtimeQuote, 3000);
  initScannerEvents();
  initDcaEvents();
});

function initScannerEvents() {
  const modal = document.getElementById('scannerModal');
  const btnOpen = document.getElementById('btnOpenScanner');
  const btnClose = document.getElementById('btnCloseScanner');
  const btnRun = document.getElementById('btnRunScan');
  if (!modal || !btnOpen) return;

  const openModal = async () => {
    modal.classList.remove('hidden');
    document.getElementById('scanInterval').value = state.interval;
    document.getElementById('scanSwing').value = document.getElementById('inputSwing').value || '4';
    try {
      const resp = await fetch('/api/scan_sp500?cached=1');
      const json = await resp.json();
      if (json.ok && json.results && json.results.length > 0) {
        renderScannerResults(json);
      }
    } catch (e) {
      // 忽略缓存读取异常
    }
  };

  const closeModal = () => modal.classList.add('hidden');

  btnOpen.addEventListener('click', openModal);
  btnClose.addEventListener('click', closeModal);
  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !modal.classList.contains('hidden')) closeModal();
  });

  btnRun.addEventListener('click', runSp500Scan);

  document.querySelectorAll('.scan-sort-th').forEach(th => {
    th.addEventListener('click', () => {
      const key = th.dataset.sort;
      if (!key) return;
      if (state.scanSortKey === key) {
        state.scanSortDir = state.scanSortDir === 'desc' ? 'asc' : 'desc';
      } else {
        state.scanSortKey = key;
        state.scanSortDir = (key === 'symbol' || key === 'dist_pct') ? 'asc' : 'desc';
      }
      updateScanSortIndicators();
      if (state.lastScanData) {
        renderScannerResults(state.lastScanData);
      }
    });
  });
}

async function runSp500Scan() {
  const interval = document.getElementById('scanInterval').value;
  const poolSize = parseInt(document.getElementById('scanPoolSize').value, 10) || 30;
  const minWr = parseFloat(document.getElementById('scanMinWr').value);
  const maxDist = parseFloat(document.getElementById('scanMaxDist').value);
  const swingLen = parseInt(document.getElementById('scanSwing').value, 10) || 4;

  const btnRun = document.getElementById('btnRunScan');
  const spinner = document.getElementById('scanSpinner');
  const badge = document.getElementById('scanBadge');
  const summary = document.getElementById('scanSummary');
  const tbody = document.getElementById('scanTableBody');

  btnRun.disabled = true;
  spinner.classList.remove('hidden');
  badge.textContent = '扫描中...';
  badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-sky-500/15 text-sky-300 border border-sky-500/30';
  summary.textContent = `正在并发扫描标普500 Top ${poolSize} (${interval.toUpperCase()}) 实时 K 线并回测 SMC 胜率，请稍候...`;
  tbody.innerHTML = '<tr><td colspan="10" class="py-12 text-center text-sky-300 font-sans">正在分析标普500权重股...</td></tr>';

  try {
    const params = new URLSearchParams({
      interval,
      pool_size: poolSize,
      min_wr: Number.isNaN(minWr) ? 55 : minWr,
      max_dist: Number.isNaN(maxDist) ? 3.0 : maxDist,
      swing_length: swingLen
    });
    const resp = await fetch(`/api/scan_sp500?${params.toString()}`);
    const json = await resp.json();
    if (!json.ok) {
      throw new Error(json.error || '扫描失败');
    }
    renderScannerResults(json);
  } catch (err) {
    badge.textContent = '扫描失败';
    badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30';
    summary.textContent = `扫描出错: ${err.message}`;
    tbody.innerHTML = `<tr><td colspan="10" class="py-12 text-center text-rose-400 font-sans">${err.message}</td></tr>`;
    showToast(`标普500扫描失败: ${err.message}`, 'error');
  } finally {
    btnRun.disabled = false;
    spinner.classList.add('hidden');
  }
}

function updateScanSortIndicators() {
  document.querySelectorAll('.scan-sort-th').forEach(th => {
    const icon = th.querySelector('.sort-icon');
    if (!icon) return;
    if (th.dataset.sort === state.scanSortKey) {
      th.classList.add('text-sky-300');
      icon.textContent = state.scanSortDir === 'asc' ? '▲' : '▼';
      icon.className = 'sort-icon text-sky-400 ml-0.5';
    } else {
      th.classList.remove('text-sky-300');
      icon.textContent = '↕';
      icon.className = 'sort-icon text-slate-600 ml-0.5';
    }
  });
}

function getSortedScanResults(results) {
  const list = [...(results || [])];
  const key = state.scanSortKey;
  if (!key || key === 'default') return list;
  const dir = state.scanSortDir === 'asc' ? 1 : -1;
  list.sort((a, b) => {
    if (key === 'symbol' || key === 'side') {
      return String(a[key] || '').localeCompare(String(b[key] || '')) * dir;
    }
    const va = Number(a[key]);
    const vb = Number(b[key]);
    return ((Number.isNaN(va) ? 0 : va) - (Number.isNaN(vb) ? 0 : vb)) * dir;
  });
  return list;
}

function renderScannerResults(data) {
  state.lastScanData = data;
  const badge = document.getElementById('scanBadge');
  const summary = document.getElementById('scanSummary');
  const tbody = document.getElementById('scanTableBody');

  badge.textContent = `命中 ${data.matched_count} 只`;
  badge.className = data.matched_count > 0
    ? 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
    : 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-800 text-slate-300 border border-slate-700';

  const failNote = data.failed_count > 0 ? ` · 跳过 ${data.failed_count} 只` : '';
  summary.innerHTML = `
    <span>周期 <strong class="text-white">${(data.interval || '').toUpperCase()}</strong> · 扫描 <strong class="text-white">${data.scanned_count}/${data.pool_size}</strong> 只${failNote} · 命中 <strong class="text-emerald-400">${data.matched_count}</strong> 只（入场区内 <strong class="text-cyan-300">${data.in_zone_count || 0}</strong> 只）</span>
    <span class="font-mono-num text-slate-500">耗时 ${data.elapsed_sec}s · 更新于 ${data.updated_at}</span>
  `;

  if (!data.results || data.results.length === 0) {
    tbody.innerHTML = '<tr><td colspan="10" class="py-12 text-center text-slate-500 font-sans">当前筛选条件下暂无符合的标的，可适当放宽「距入场区≤%」或降低「最低胜率%」。</td></tr>';
    return;
  }

  updateScanSortIndicators();
  const sortedResults = getSortedScanResults(data.results);
  const watchSet = new Set(loadWatchlist());
  tbody.innerHTML = sortedResults.map(item => {
    const isLong = item.side === 'LONG';
    const sideBadge = isLong
      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
      : 'bg-rose-500/15 text-rose-300 border-rose-500/30';
    const chgColor = item.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const chgSign = item.change_pct >= 0 ? '+' : '';
    const distBadge = item.in_zone
      ? '<span class="px-1.5 py-0.5 rounded bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 font-sans font-semibold">入场区内</span>'
      : `<span class="text-slate-300">${item.dist_pct.toFixed(2)}%</span>`;
    const hasExp = item.expectancy_r !== null && item.expectancy_r !== undefined && !Number.isNaN(Number(item.expectancy_r));
    const expNum = hasExp ? Number(item.expectancy_r) : 0;
    const expColor = !hasExp ? 'text-slate-500' : (expNum >= 0 ? 'text-emerald-400' : 'text-rose-400');
    const expText = !hasExp ? '--' : `${expNum >= 0 ? '+' : ''}${expNum.toFixed(2)}R`;
    const estWrText = (item.estimated_win_rate !== null && item.estimated_win_rate !== undefined)
      ? `${Number(item.estimated_win_rate).toFixed(1)}%`
      : '--';
    const rawWrText = (item.overall_wr_15 !== null && item.overall_wr_15 !== undefined)
      ? `1.5R ${item.overall_wr_15}%`
      : '暂无样本';
    const trendLabel = item.trend === 'BULLISH' ? '多头' : (item.trend === 'BEARISH' ? '空头' : '震荡');
    const isAdded = watchSet.has(item.symbol);
    const addBtnClass = isAdded
      ? 'btn-add-watch px-2.5 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-[11px] font-semibold cursor-default'
      : 'btn-add-watch px-2.5 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[11px] font-semibold transition cursor-pointer';

    return `
      <tr class="hover:bg-slate-800/50 transition">
        <td class="py-2.5 px-2.5">
          <div class="font-bold text-white">${item.symbol}</div>
          <div class="text-[10px] text-slate-500 font-sans max-w-[140px] truncate" title="${item.setup_source}">${item.setup_source}</div>
        </td>
        <td class="py-2.5 px-2.5">
          <div class="text-white font-semibold">$${item.price.toFixed(2)}</div>
          <div class="text-[10px] ${chgColor}">${chgSign}${item.change_pct.toFixed(2)}%</div>
        </td>
        <td class="py-2.5 px-2.5 font-sans">
          <div class="flex items-center gap-1.5">
            <span class="px-1.5 py-0.5 rounded text-[10px] font-bold border ${sideBadge}">${isLong ? '做多' : '做空'}</span>
            <span class="text-[10px] text-slate-400">${trendLabel}</span>
          </div>
        </td>
        <td class="py-2.5 px-2.5">
          <div class="text-cyan-300 font-bold text-sm">${estWrText}</div>
          <div class="text-[10px] text-slate-500">${rawWrText}</div>
        </td>
        <td class="py-2.5 px-2.5">
          <div class="${expColor} font-semibold">${expText}</div>
          <div class="text-[10px] text-slate-500">${item.total_samples} 样本</div>
        </td>
        <td class="py-2.5 px-2.5 text-slate-200">
          <div>$${item.entry_low.toFixed(2)} - $${item.entry_high.toFixed(2)}</div>
          <div class="text-[10px] text-slate-500">挂单 $${item.entry_opt.toFixed(2)}</div>
        </td>
        <td class="py-2.5 px-2.5">${distBadge}</td>
        <td class="py-2.5 px-2.5">
          <div class="text-rose-400">SL $${item.sl.toFixed(2)}</div>
          <div class="text-emerald-400">TP2 $${item.tp2.toFixed(2)}</div>
        </td>
        <td class="py-2.5 px-2.5 text-sky-400 font-semibold">1 : ${item.rr_ratio}</td>
        <td class="py-2.5 px-2.5 text-right font-sans">
          <button data-add-sym="${item.symbol}" ${isAdded ? 'disabled' : ''} class="${addBtnClass}">
            ${isAdded ? '已添加' : '添加自选'}
          </button>
        </td>
      </tr>
    `;
  }).join('');

  tbody.querySelectorAll('.btn-add-watch').forEach(btn => {
    btn.addEventListener('click', () => {
      const sym = btn.dataset.addSym;
      if (addToWatchlist(sym)) {
        syncScannerWatchButtons();
      }
    });
  });
}

async function fetchRealtimeQuote() {
  if (!state.data || state.data.is_mock || state.isQuoteFetching) return;
  state.isQuoteFetching = true;
  try {
    const sym = state.data.symbol;
    const resp = await fetch(`/api/quote?symbol=${encodeURIComponent(sym)}`);
    if (!resp.ok) return;
    const res = await resp.json();
    if (!res.ok || !state.data || state.data.symbol !== res.symbol) return;

    state.data.latest_close = res.price;
    state.data.change_pct = res.change_pct;
    state.data.quote_session = res.session;
    state.data.quote_source = res.source;
    state.data.quote_time = res.updated_at;

    if (state.data.candles && state.data.candles.length > 0) {
      const lastBar = state.data.candles[state.data.candles.length - 1];
      lastBar.close = res.price;
      lastBar.high = Math.max(lastBar.high, res.price);
      lastBar.low = Math.min(lastBar.low, res.price);
    }
    if (res.paper_account) {
      state.paperAccount = res.paper_account;
    }

    updateSummaryCards();
    drawChart();

    if (state.activeTab === 'plan') {
      const panelEl = document.getElementById('panelContent');
      if (panelEl && !panelEl.contains(document.activeElement)) {
        renderSidePanel();
      }
    } else if (state.activeTab === 'paper') {
      const panelEl = document.getElementById('panelContent');
      if (panelEl && !panelEl.contains(document.activeElement)) {
        renderSidePanel();
      }
    }
  } catch (e) {
    // 忽略偶发轮询超时
  } finally {
    state.isQuoteFetching = false;
  }
}

async function submitPaperOrder(payload, switchToPaperTab = false) {
  try {
    const resp = await fetch('/api/paper/order', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const res = await resp.json();
    if (!res.ok) {
      showToast(res.error || '下单失败', 'error');
      return;
    }
    state.paperAccount = res.account;
    updateSummaryCards();
    if (switchToPaperTab) {
      state.activeTab = 'paper';
      document.querySelectorAll('.tab-btn').forEach(b => {
        b.className = b.dataset.tab === 'paper'
          ? 'tab-btn py-1.5 rounded-lg bg-sky-600 text-white shadow transition'
          : 'tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition';
      });
    }
    renderSidePanel();
    showToast(`模拟委托已提交 (${payload.symbol} ${payload.side} ${payload.qty}股)`, 'success');
  } catch (err) {
    showToast(`模拟下单异常: ${err.message}`, 'error');
  }
}


// ===========================
// QQQM & SPY 定投分析模块
// ===========================
const dcaState = {
  data: null,
  hoverIdx: null,
};

function initDcaEvents() {
  const modal = document.getElementById('dcaModal');
  const btnOpen = document.getElementById('btnOpenDca');
  const btnClose = document.getElementById('btnCloseDca');
  const btnRun = document.getElementById('btnRunDca');
  const qInput = document.getElementById('dcaQqqmPct');
  const spyLabel = document.getElementById('dcaSpyPctLabel');
  if (!modal || !btnOpen) return;

  const syncSpyPct = () => {
    const q = Math.max(0, Math.min(100, parseFloat(qInput.value) || 0));
    spyLabel.textContent = `SPY ${(100 - q).toFixed(0)}%`;
  };
  qInput.addEventListener('input', syncSpyPct);
  syncSpyPct();

  const openModal = () => {
    modal.classList.remove('hidden');
    if (!dcaState.data) {
      runDcaAnalysis(false);
    } else {
      requestAnimationFrame(drawDcaChart);
    }
  };
  const closeModal = () => modal.classList.add('hidden');

  btnOpen.addEventListener('click', openModal);
  btnClose.addEventListener('click', closeModal);
  modal.addEventListener('click', (e) => {
    if (e.target === modal) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !modal.classList.contains('hidden')) closeModal();
  });

  btnRun.addEventListener('click', () => runDcaAnalysis(false));
  ['dcaFreq', 'dcaYears', 'dcaFeeMode'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('change', () => runDcaAnalysis(false));
  });

  const canvas = document.getElementById('dcaCanvas');
  if (canvas) {
    canvas.addEventListener('mousemove', (e) => {
      if (!dcaState.data || !dcaState.data.backtest.series.length) return;
      const rect = canvas.getBoundingClientRect();
      const padLeft = 14;
      const padRight = 68;
      const plotW = Math.max(1, rect.width - padLeft - padRight);
      const x = e.clientX - rect.left;
      const ratio = Math.max(0, Math.min(1, (x - padLeft) / plotW));
      const n = dcaState.data.backtest.series.length;
      dcaState.hoverIdx = Math.round(ratio * (n - 1));
      drawDcaChart();
    });
    canvas.addEventListener('mouseleave', () => {
      dcaState.hoverIdx = null;
      drawDcaChart();
      const hud = document.getElementById('dcaChartHud');
      if (hud) hud.textContent = '悬停查看各时期市值';
    });
  }

  window.addEventListener('resize', () => {
    if (!modal.classList.contains('hidden') && dcaState.data) {
      drawDcaChart();
    }
  });
}

async function runDcaAnalysis(forceRefresh = false) {
  const budget = parseFloat(document.getElementById('dcaBudget').value);
  const qqqmPct = parseFloat(document.getElementById('dcaQqqmPct').value);
  const freq = document.getElementById('dcaFreq').value;
  const years = parseInt(document.getElementById('dcaYears').value, 10) || 3;
  const feeMode = document.getElementById('dcaFeeMode').value;

  const btnRun = document.getElementById('btnRunDca');
  const spinner = document.getElementById('dcaSpinner');
  const badge = document.getElementById('dcaBadge');
  const placeholder = document.getElementById('dcaPlaceholder');
  const content = document.getElementById('dcaContent');

  btnRun.disabled = true;
  spinner.classList.remove('hidden');
  badge.textContent = '计算中...';
  badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-sky-500/15 text-sky-300 border border-sky-500/30';

  if (!dcaState.data) {
    placeholder.classList.remove('hidden');
    placeholder.textContent = '正在拉取 QQQM 与 SPY 近 5 年复权日线并回测定投方案...';
    content.classList.add('hidden');
  }

  try {
    const params = new URLSearchParams({
      budget: Number.isNaN(budget) ? 225 : budget,
      qqqm_pct: Number.isNaN(qqqmPct) ? 70 : qqqmPct,
      freq,
      years,
      fee_mode: feeMode,
      refresh: forceRefresh ? '1' : '0'
    });
    const resp = await fetch(`/api/dca/analyze?${params.toString()}`);
    const json = await resp.json();
    if (!json.ok) throw new Error(json.error || '定投分析失败');

    dcaState.data = json;
    dcaState.hoverIdx = null;
    renderDcaResults(json);
  } catch (err) {
    badge.textContent = '加载失败';
    badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-rose-500/15 text-rose-300 border border-rose-500/30';
    placeholder.classList.remove('hidden');
    placeholder.textContent = `加载出错: ${err.message}`;
    content.classList.add('hidden');
    showToast(`定投分析失败: ${err.message}`, 'error');
  } finally {
    btnRun.disabled = false;
    spinner.classList.add('hidden');
  }
}

function renderDcaResults(data) {
  const badge = document.getElementById('dcaBadge');
  const placeholder = document.getElementById('dcaPlaceholder');
  const content = document.getElementById('dcaContent');

  placeholder.classList.add('hidden');
  content.classList.remove('hidden');

  badge.textContent = `更新至 ${data.as_of}`;
  badge.className = 'px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/30';

  const combo = data.backtest.combo;
  const freqMap = { monthly: '每月', biweekly: '双周', weekly: '每周' };
  const retSign = combo.profit >= 0 ? '+' : '';
  const retColor = combo.profit >= 0 ? 'text-emerald-400' : 'text-rose-400';

  document.getElementById('dcaKpiContributed').textContent = `$${combo.contributed.toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
  document.getElementById('dcaKpiOrders').textContent = `${freqMap[data.params.freq] || '定期'}定投 · 共 ${combo.orders} 期`;
  document.getElementById('dcaKpiValue').textContent = `$${combo.final_value.toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
  document.getElementById('dcaKpiSpan').textContent = `${data.start_date} → ${data.as_of}`;
  const retEl = document.getElementById('dcaKpiReturn');
  retEl.textContent = `${retSign}$${combo.profit.toFixed(2)} (${retSign}${combo.return_pct}%)`;
  retEl.className = `text-lg font-bold font-mono-num mt-1 ${retColor}`;
  document.getElementById('dcaKpiAnn').textContent = combo.ann_return_pct !== null ? `参考年化约 ${combo.ann_return_pct}%` : '--';
  document.getElementById('dcaKpiFees').textContent = `$${combo.total_fees.toFixed(2)} (${combo.fee_drag_pct}%)`;
  document.getElementById('dcaKpiCorr').textContent = data.corr_1y !== null ? `近1年相关性 ${data.corr_1y}` : '--';

  const sigStyles = {
    buy: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    mild: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40',
    wait: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    avoid: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
    strong_buy: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
    add: 'bg-cyan-500/20 text-cyan-300 border-cyan-500/40',
    mild_add: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
    normal: 'bg-slate-800 text-slate-300 border-slate-700',
  };

  const scoreColor = (sc) => {
    if (sc >= 75) return 'text-emerald-400';
    if (sc >= 55) return 'text-cyan-300';
    if (sc >= 40) return 'text-amber-300';
    return 'text-rose-400';
  };

  const barColor = (sc) => {
    if (sc >= 75) return 'bg-emerald-500';
    if (sc >= 55) return 'bg-cyan-500';
    if (sc >= 40) return 'bg-amber-500';
    return 'bg-rose-500';
  };

  const cardsHtml = ['QQQM', 'SPY'].map(sym => {
    const etf = data.etfs[sym];
    const sw = etf.swing || {};
    const pl = sw.plan || {};
    const bd = sw.breakdown || {};
    const chgSign = etf.change_pct >= 0 ? '+' : '';
    const chgColor = etf.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const pctWeight = sym === 'QQQM' ? data.params.qqqm_pct : data.params.spy_pct;
    const allocUsd = sym === 'QQQM' ? data.params.alloc_qqqm_usd : data.params.alloc_spy_usd;
    const fee = etf.order_fee;

    const entryDistTxt = pl.in_entry_zone
      ? '<span class="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-sans">已进入低吸区</span>'
      : (pl.dist_to_entry_pct < 0
          ? `<span class="text-amber-300">需回调 ${pl.dist_to_entry_pct.toFixed(1)}%</span>`
          : `<span class="text-sky-300">距区间 +${pl.dist_to_entry_pct.toFixed(1)}%</span>`);

    const tiersHtml = (etf.drawdown_tiers || []).map(t => {
      const badgeCls = t.triggered
        ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-semibold'
        : 'bg-slate-900 text-slate-400 border-slate-800';
      const distTxt = t.triggered ? '已触发' : `距现价 ${t.dist_pct.toFixed(1)}%`;
      const multTag = t.multiplier ? `<span class="px-1 rounded bg-amber-500/20 text-amber-300 font-semibold">${t.multiplier}x</span>` : '';
      const amtTxt = t.suggested_amount_usd ? ` · $${Math.round(t.suggested_amount_usd)}` : '';
      return `
        <div class="px-2 py-1 rounded-lg border text-[10px] font-mono-num ${badgeCls}">
          <div class="flex items-center justify-between gap-1">
            <span>${t.label} ${multTag}</span>
            <span class="text-white font-semibold">$${t.target_price.toFixed(2)}</span>
          </div>
          <div class="text-[10px] ${t.triggered ? 'text-emerald-300' : 'text-slate-500'} font-sans">${distTxt}${amtTxt}</div>
        </div>
      `;
    }).join('');

    const hintHtml = etf.sweet_spot_hint
      ? `<div class="text-[11px] text-amber-200/90 bg-amber-950/30 border border-amber-500/30 rounded-lg px-2.5 py-1.5 leading-relaxed">💡 ${etf.sweet_spot_hint}</div>`
      : '';

    const reasonsHtml = (etf.reasons || []).map(r => `<li class="flex items-start gap-1.5"><span class="text-cyan-400">•</span><span>${r}</span></li>`).join('');

    const sc = Number(sw.score || 0);
    return `
      <div class="p-3.5 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2.5 text-xs">
        <div class="flex items-start justify-between gap-2">
          <div>
            <div class="flex items-center gap-2 flex-wrap">
              <span class="text-base font-bold text-white font-mono-num">${sym}</span>
              <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold border ${sigStyles[sw.verdict_level] || sigStyles.normal}">${sw.verdict || etf.signal}</span>
              <span class="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 font-mono-num">1D ${sw.smc_trend_1d || 'NEUTRAL'}</span>
            </div>
            <div class="text-[11px] text-slate-400 mt-0.5">${etf.index_name} · 费率 ${etf.expense_ratio_pct}%/年</div>
          </div>
          <div class="text-right font-mono-num">
            <div class="text-base font-bold text-white">$${etf.price.toFixed(2)}</div>
            <div class="text-[11px] ${chgColor}">${chgSign}${etf.change_pct.toFixed(2)}%</div>
          </div>
        </div>

        <!-- 波段总评分条 + 4因子拆解 -->
        <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800/90 space-y-1.5">
          <div class="flex items-center justify-between">
            <span class="text-[11px] font-semibold text-slate-200">当前波段时机评分</span>
            <span class="text-sm font-bold font-mono-num ${scoreColor(sc)}">${sc} / 100</span>
          </div>
          <div class="w-full h-2 rounded-full bg-slate-800 overflow-hidden">
            <div style="width: ${Math.max(4, Math.min(100, sc))}%" class="h-full transition-all ${barColor(sc)}"></div>
          </div>
          <div class="grid grid-cols-4 gap-1 text-[10px] font-mono-num text-slate-400 pt-0.5">
            <span>回撤 <strong class="text-slate-200">${bd.drawdown ?? 0}</strong>/25</span>
            <span>均线 <strong class="text-slate-200">${bd.ma_pos ?? 0}</strong>/25</span>
            <span>动能 <strong class="text-slate-200">${bd.momentum ?? 0}</strong>/25</span>
            <span class="text-right">SMC <strong class="text-slate-200">${bd.smc ?? 0}</strong>/25</span>
          </div>
        </div>

        <!-- 波段执行点位 -->
        <div class="grid grid-cols-2 gap-1.5 text-[11px] font-mono-num">
          <div class="p-2 rounded-lg bg-cyan-950/25 border border-cyan-500/30">
            <div class="text-[10px] text-cyan-300 flex items-center justify-between gap-1">
              <span class="font-sans">理想低吸区间</span>
              ${entryDistTxt}
            </div>
            <div class="font-bold text-white mt-0.5">$${Number(pl.entry_low || 0).toFixed(2)} - $${Number(pl.entry_high || 0).toFixed(2)}</div>
            <div class="text-[10px] text-slate-400 font-sans truncate">${pl.entry_source || '--'}</div>
          </div>
          <div class="p-2 rounded-lg bg-rose-950/25 border border-rose-500/30">
            <div class="text-[10px] text-rose-300 font-sans">防守止损 (SL)</div>
            <div class="font-bold text-rose-400 mt-0.5">$${Number(pl.stop_loss || 0).toFixed(2)}</div>
            <div class="text-[10px] text-slate-400">右侧突破价: <span class="text-amber-300">$${Number(pl.breakout_price || 0).toFixed(2)}</span></div>
          </div>
          <div class="p-2 rounded-lg bg-emerald-950/25 border border-emerald-500/30">
            <div class="text-[10px] text-emerald-300 font-sans">目标止盈 TP1 / TP2</div>
            <div class="font-bold text-emerald-400 mt-0.5">$${Number(pl.tp1 || 0).toFixed(2)} / $${Number(pl.tp2 || 0).toFixed(2)}</div>
          </div>
          <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
            <div class="text-[10px] text-slate-400 font-sans">盈亏比对比 (TP2)</div>
            <div class="mt-0.5 text-slate-200">现价 <strong class="${pl.rr_current >= 2 ? 'text-emerald-400' : 'text-amber-300'}">1:${pl.rr_current}</strong> · 等回踩 <strong class="text-cyan-300">1:${pl.rr_entry}</strong></div>
          </div>
        </div>

        <div class="grid grid-cols-4 gap-1.5 font-mono-num text-[11px] bg-slate-900/70 p-2 rounded-lg border border-slate-800/80">
          <div>
            <span class="text-slate-500 block text-[10px]">52周回撤</span>
            <span class="${etf.dd_52w_pct <= -10 ? 'text-amber-300 font-semibold' : 'text-slate-200'}">${etf.dd_52w_pct.toFixed(1)}%</span>
          </div>
          <div>
            <span class="text-slate-500 block text-[10px]">MA50 / MA200</span>
            <span class="text-slate-200">${etf.ma50.toFixed(0)}/${etf.ma200.toFixed(0)}</span>
          </div>
          <div>
            <span class="text-slate-500 block text-[10px]">RSI(14)</span>
            <span class="${etf.rsi14 <= 35 ? 'text-emerald-300 font-semibold' : (etf.rsi14 >= 70 ? 'text-rose-300 font-semibold' : 'text-slate-200')}">${etf.rsi14.toFixed(1)}</span>
          </div>
          <div>
            <span class="text-slate-500 block text-[10px]">布林 %B</span>
            <span class="text-slate-200">${sw.bb_pct_b !== undefined ? sw.bb_pct_b.toFixed(2) : '--'}</span>
          </div>
        </div>

        <ul class="space-y-1 text-[11px] text-slate-400 leading-relaxed">${reasonsHtml}</ul>

        <div class="pt-1 border-t border-slate-800/80 space-y-1.5">
          <div class="text-[10px] text-slate-500 flex items-center justify-between">
            <span>定投倍速参考（52周高 $${etf.high_52w.toFixed(2)}）· 当前建议 <strong class="text-amber-300 font-mono-num">${etf.current_multiplier || 1}x ($${Math.round(etf.suggested_buy_usd || allocUsd)})</strong></span>
            <span class="font-mono-num text-slate-300">基准 ${pctWeight}% ($${allocUsd.toFixed(0)}) · 费 $${fee.total_fee.toFixed(2)} (${fee.fee_drag_pct.toFixed(2)}%)</span>
          </div>
          <div class="grid grid-cols-4 gap-1">${tiersHtml}</div>
          ${hintHtml}
        </div>
      </div>
    `;
  }).join('');

  document.getElementById('dcaEtfCards').innerHTML = cardsHtml;

  const rows = [
    { label: `组合 (${data.params.qqqm_pct}% QQQM / ${data.params.spy_pct}% SPY)`, color: 'text-cyan-300', d: data.backtest.combo },
    { label: '100% QQQM（基准）', color: 'text-emerald-300', d: data.backtest.qqqm_only },
    { label: '100% SPY（基准）', color: 'text-amber-300', d: data.backtest.spy_only },
  ];
  document.getElementById('dcaCompareBody').innerHTML = rows.map(r => {
    const s = r.d.profit >= 0 ? '+' : '';
    const c = r.d.profit >= 0 ? 'text-emerald-400' : 'text-rose-400';
    return `
      <tr class="hover:bg-slate-900/70 transition">
        <td class="py-2 px-3 font-sans font-semibold ${r.color}">${r.label}</td>
        <td class="py-2 px-3 text-slate-200">$${r.d.contributed.toLocaleString('en-US', { minimumFractionDigits: 2 })}</td>
        <td class="py-2 px-3 text-white font-semibold">$${r.d.final_value.toLocaleString('en-US', { minimumFractionDigits: 2 })}</td>
        <td class="py-2 px-3 ${c}">${s}$${r.d.profit.toFixed(2)}</td>
        <td class="py-2 px-3 ${c} font-semibold">${s}${r.d.return_pct}%</td>
        <td class="py-2 px-3 text-slate-300">${r.d.ann_return_pct !== null ? `${r.d.ann_return_pct}%` : '--'}</td>
        <td class="py-2 px-3 text-amber-300">$${r.d.total_fees.toFixed(2)}</td>
        <td class="py-2 px-3 text-slate-400">${r.d.fee_drag_pct}%</td>
      </tr>
    `;
  }).join('');

  requestAnimationFrame(drawDcaChart);
}

function drawDcaChart() {
  const canvas = document.getElementById('dcaCanvas');
  const wrapper = document.getElementById('dcaCanvasWrapper');
  if (!canvas || !wrapper || !dcaState.data) return;

  const series = dcaState.data.backtest.series || [];
  if (series.length < 2) return;

  const dpr = window.devicePixelRatio || 1;
  const rect = wrapper.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  canvas.width = Math.floor(rect.width * dpr);
  canvas.height = Math.floor(rect.height * dpr);
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const W = rect.width;
  const H = rect.height;
  const padLeft = 14;
  const padRight = 68;
  const padTop = 18;
  const padBottom = 26;
  const plotW = W - padLeft - padRight;
  const plotH = H - padTop - padBottom;

  ctx.fillStyle = '#0b1120';
  ctx.fillRect(0, 0, W, H);

  let maxVal = 0;
  for (const pt of series) {
    maxVal = Math.max(maxVal, pt.contributed, pt.combo, pt.qqqm_only, pt.spy_only);
  }
  maxVal = Math.max(maxVal * 1.08, 100);
  const minVal = 0;

  const xOf = (i) => padLeft + (i / (series.length - 1)) * plotW;
  const yOf = (v) => padTop + ((maxVal - v) / (maxVal - minVal)) * plotH;

  // 网格线与右侧刻度
  ctx.strokeStyle = '#1e293b';
  ctx.lineWidth = 1;
  ctx.font = '10px "JetBrains Mono", monospace';
  ctx.fillStyle = '#64748b';
  ctx.textAlign = 'left';
  const rows = 4;
  for (let r = 0; r <= rows; r++) {
    const y = padTop + (r / rows) * plotH;
    const val = maxVal - (r / rows) * (maxVal - minVal);
    ctx.beginPath();
    ctx.moveTo(padLeft, y);
    ctx.lineTo(W - padRight, y);
    ctx.stroke();
    ctx.fillText(`$${Math.round(val).toLocaleString('en-US')}`, W - padRight + 6, y + 3.5);
  }

  // X 轴时间刻度
  ctx.textAlign = 'center';
  ctx.fillStyle = '#64748b';
  const step = Math.max(1, Math.floor(series.length / 5));
  for (let i = 0; i < series.length; i += step) {
    ctx.fillText(series[i].date.slice(0, 7), xOf(i), H - 8);
  }

  const drawLine = (key, color, width = 1.8, dash = []) => {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash(dash);
    ctx.beginPath();
    series.forEach((pt, idx) => {
      const x = xOf(idx);
      const y = yOf(pt[key]);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.restore();
  };

  drawLine('contributed', '#64748b', 1.4, [4, 4]);
  drawLine('spy_only', '#fbbf24', 1.6);
  drawLine('qqqm_only', '#34d399', 1.6);
  drawLine('combo', '#22d3ee', 2.4);

  if (dcaState.hoverIdx !== null && dcaState.hoverIdx >= 0 && dcaState.hoverIdx < series.length) {
    const idx = dcaState.hoverIdx;
    const pt = series[idx];
    const x = xOf(idx);

    ctx.save();
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.5)';
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(x, padTop);
    ctx.lineTo(x, H - padBottom);
    ctx.stroke();
    ctx.restore();

    [['combo', '#22d3ee'], ['qqqm_only', '#34d399'], ['spy_only', '#fbbf24']].forEach(([k, c]) => {
      ctx.fillStyle = c;
      ctx.beginPath();
      ctx.arc(x, yOf(pt[k]), 3.2, 0, Math.PI * 2);
      ctx.fill();
    });

    const hud = document.getElementById('dcaChartHud');
    if (hud) {
      hud.innerHTML = `<span class="text-slate-300">${pt.date}</span> · 投入 $${pt.contributed.toFixed(0)} · <span class="text-cyan-300">组合 $${pt.combo.toFixed(0)}</span> · <span class="text-emerald-300">QQQM $${pt.qqqm_only.toFixed(0)}</span> · <span class="text-amber-300">SPY $${pt.spy_only.toFixed(0)}</span>`;
    }
  }
}
