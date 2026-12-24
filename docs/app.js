/* trading_boy — дашборд. Ванильный JS без зависимостей.
 *
 * Читает data.json (или data.example.json, пока робот ни разу не обновлял данные),
 * рисует свечной график со скользящими средними и сделками, показывает портфель.
 */

"use strict";

const REFRESH_MS = 5 * 60 * 1000; // как часто перечитывать данные
const AGO_TICK_MS = 30 * 1000; // как часто пересчитывать «обновлено N мин назад»
const STALE_MS = 2 * 60 * 60 * 1000; // после сколького данные считаются устаревшими

const ACTIONS_URL = "https://github.com/nssadovnikov2/trading_boy/actions/workflows/trade.yml";

const state = { data: null, demo: false, tab: null, layout: null };

const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });

/* ---------------------------------------------------------------- утилиты */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function number(value) {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? fmt.format(parsed) : String(value ?? "—");
}

function moneyText(value, currency) {
  return value === null || value === undefined ? "—" : `${number(value)} ${currency || ""}`.trim();
}

function localTime(iso) {
  if (!iso) return "—";
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return "—";
  return moment.toLocaleString("ru-RU", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function chartLabel(iso, withDate) {
  const moment = new Date(iso);
  const time = moment.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  if (!withDate) return time;
  const day = moment.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" });
  return `${day} ${time}`;
}

function shortStatus(status) {
  return String(status || "").replace("EXECUTION_REPORT_STATUS_", "");
}

function figiName(figi, data) {
  const known = data.instruments.find((item) => item.figi === figi);
  return known ? known.id : figi;
}

/* ---------------------------------------------------------------- данные */

async function loadData() {
  let response = await fetch("data.json", { cache: "no-store" });
  let demo = false;
  if (!response.ok) {
    response = await fetch("data.example.json", { cache: "no-store" });
    demo = response.ok;
  }
  if (!response.ok) {
    document.body.prepend(el("div", "stale", "Не удалось загрузить данные дашборда."));
    return;
  }
  state.data = await response.json();
  state.demo = demo;
  await render();
}

/* ---------------------------------------------------------------- шапка */

function renderHeader() {
  const data = state.data;
  $("version").textContent = `v${data.version}`;
  const badge = $("mode-badge");
  badge.textContent = data.mode_title.split(" — ")[0].toUpperCase();
  badge.className = `badge ${data.mode === "real" ? "real" : "sandbox"}`;
  $("demo").classList.toggle("hidden", !state.demo);
  $("actions-link").href = ACTIONS_URL;
  const news = data.news ? data.news.items : [];
  $("news-count").textContent = news.length ? `новостей: ${news.length} за ${data.news.window_hours} ч` : "";
  updateAgo();
  renderStale();
}

function updateAgo() {
  if (!state.data) return;
  const minutes = Math.max(0, Math.round((Date.now() - new Date(state.data.updated_at).getTime()) / 60000));
  $("updated").textContent = minutes < 1 ? "только что" : `обновлено ${minutes} мин назад`;
}

function renderStale() {
  if (!state.data) return;
  const age = Date.now() - new Date(state.data.updated_at).getTime();
  const stale = !state.demo && age > STALE_MS;
  $("stale").classList.toggle("hidden", !stale);
  $("stale").querySelector("a").href = ACTIONS_URL;
}

/* ---------------------------------------------------------------- карточки */

function renderCards() {
  const { portfolio } = state.data;
  const cards = [
    ["Портфель", portfolio.total ? moneyText(portfolio.total.value, portfolio.total.currency) : "—"],
    ["Деньги", portfolio.cash.length ? portfolio.cash.map((m) => moneyText(m.value, m.currency)).join(" · ") : "—"],
    ["Активные заявки", String(portfolio.active_orders.length)],
    ["Сделок всего", String(portfolio.trades_total)],
  ];
  const holder = $("cards");
  holder.replaceChildren();
  for (const [label, value] of cards) {
    const card = el("div", "card");
    card.append(el("div", "label", label), el("div", "value", value));
    holder.append(card);
  }
}

/* ---------------------------------------------------------------- табы и график */

function renderTabs() {
  const instruments = state.data.instruments;
  if (!instruments.find((item) => item.id === state.tab)) {
    state.tab = instruments[0] ? instruments[0].id : null;
  }
  const holder = $("tabs");
  holder.replaceChildren();
  if (instruments.length < 2) holder.classList.add("hidden");
  else {
    holder.classList.remove("hidden");
    for (const instrument of instruments) {
      const button = el("button", `tab${instrument.id === state.tab ? " active" : ""}`, instrument.id);
      button.addEventListener("click", () => {
        state.tab = instrument.id;
        renderTabs();
        renderInstrument();
      });
      holder.append(button);
    }
  }
}

function renderInstrument() {
  const instrument = state.data.instruments.find((item) => item.id === state.tab);
  if (!instrument) return;
  const note = [];
  note.push(`лот: ${instrument.lot}`);
  if (instrument.last_signal) note.push(`последний сигнал: ${instrument.last_signal}`);
  if (instrument.last_action) note.push(instrument.last_action);
  $("instrument-note").textContent = note.join(" · ");
  $("legend-fast").textContent = state.data.strategy.fast_period;
  $("legend-slow").textContent = state.data.strategy.slow_period;
  drawChart(instrument);
}

function drawChart(instrument) {
  const canvas = $("chart");
  const box = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(box.width * dpr));
  canvas.height = Math.max(1, Math.round(box.height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = box.width;
  const height = box.height;
  ctx.clearRect(0, 0, width, height);

  const candles = instrument.candles;
  if (!candles.length) {
    ctx.fillStyle = "#8b949e";
    ctx.font = "14px -apple-system, Arial, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("Нет свечей — дождитесь первого прохода робота", width / 2, height / 2);
    state.layout = null;
    return;
  }

  const padLeft = 8, padTop = 12, padRight = 60, padBottom = 24;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const n = candles.length;
  // Если график захватывает больше суток, подписи времени получают дату.
  const withDate =
    new Date(candles[n - 1].t) - new Date(candles[0].t) > 24 * 60 * 60 * 1000;

  const highs = candles.map((c) => Number.parseFloat(c.h));
  const lows = candles.map((c) => Number.parseFloat(c.l));
  const smaValues = [...instrument.sma_fast, ...instrument.sma_slow]
    .map((value) => (value === null ? Number.NaN : Number.parseFloat(value)))
    .filter((value) => Number.isFinite(value));
  let max = Math.max(...highs, ...smaValues);
  let min = Math.min(...lows, ...smaValues);
  if (max === min) { max += 1; min -= 1; }
  const padding = (max - min) * 0.05;
  max += padding;
  min -= padding;

  const x = (index) => padLeft + ((index + 0.5) * plotW) / n;
  const y = (price) => padTop + ((max - price) / (max - min)) * plotH;

  // Сетка и подписи цен справа.
  ctx.font = "11px -apple-system, Arial, sans-serif";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  for (let line = 0; line <= 4; line++) {
    const price = min + ((max - min) * line) / 4;
    const py = y(price);
    ctx.strokeStyle = "rgba(48, 54, 61, 0.7)";
    ctx.beginPath();
    ctx.moveTo(padLeft, py);
    ctx.lineTo(padLeft + plotW, py);
    ctx.stroke();
    ctx.fillStyle = "#8b949e";
    ctx.fillText(number(price), padLeft + plotW + 6, py);
  }

  // Подписи времени снизу.
  const step = Math.max(1, Math.round(n / 8));
  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  for (let index = 0; index < n; index += step) {
    ctx.fillStyle = "#8b949e";
    ctx.fillText(chartLabel(candles[index].t, withDate), x(index), padTop + plotH + 6);
  }

  // Свечи.
  const bodyW = Math.max(1.5, (plotW / n) * 0.72);
  candles.forEach((candle, index) => {
    const open = Number.parseFloat(candle.o);
    const close = Number.parseFloat(candle.c);
    const px = x(index);
    const rising = close >= open;
    ctx.strokeStyle = rising ? "#3fb950" : "#f85149";
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(px, y(Number.parseFloat(candle.h)));
    ctx.lineTo(px, y(Number.parseFloat(candle.l)));
    ctx.stroke();
    const top = y(Math.max(open, close));
    const bottom = y(Math.min(open, close));
    ctx.fillRect(px - bodyW / 2, top, bodyW, Math.max(1, bottom - top));
  });

  // Скользящие средние.
  drawLine(ctx, instrument.sma_fast, x, y, "#58a6ff");
  drawLine(ctx, instrument.sma_slow, x, y, "#d29922");

  // Маркеры сделок.
  const byCandle = new Map(instrument.trades.map((trade) => [trade.candle_time, trade]));
  candles.forEach((candle, index) => {
    const trade = byCandle.get(candle.t);
    if (!trade) return;
    const px = x(index);
    const buy = trade.side === "BUY";
    const py = buy ? y(Number.parseFloat(candle.l)) + 10 : y(Number.parseFloat(candle.h)) - 10;
    ctx.fillStyle = buy ? "#3fb950" : "#f85149";
    ctx.beginPath();
    if (buy) {
      ctx.moveTo(px, py - 6);
      ctx.lineTo(px - 5, py + 3);
      ctx.lineTo(px + 5, py + 3);
    } else {
      ctx.moveTo(px, py + 6);
      ctx.lineTo(px - 5, py - 3);
      ctx.lineTo(px + 5, py - 3);
    }
    ctx.closePath();
    ctx.fill();
  });

  state.layout = { padLeft, plotW, candles, instrument };
}

function drawLine(ctx, values, x, y, color) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.6;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let started = false;
  values.forEach((value, index) => {
    if (value === null) return;
    const px = x(index);
    const py = y(Number.parseFloat(value));
    if (started) ctx.lineTo(px, py);
    else { ctx.moveTo(px, py); started = true; }
  });
  ctx.stroke();
}

/* ---------------------------------------------------------------- наведение на график */

function onHover(event) {
  const layout = state.layout;
  const tooltip = $("tooltip");
  if (!layout) {
    tooltip.classList.add("hidden");
    return;
  }
  const box = $("chart").getBoundingClientRect();
  const relativeX = event.clientX - box.left;
  const n = layout.candles.length;
  const index = Math.min(n - 1, Math.max(0, Math.floor(((relativeX - layout.padLeft) / layout.plotW) * n)));
  const candle = layout.candles[index];
  const trade = layout.instrument.trades.find((item) => item.candle_time === candle.t);

  const rows = [
    ["O", number(candle.o)],
    ["H", number(candle.h)],
    ["L", number(candle.l)],
    ["C", number(candle.c)],
    ["V", number(candle.v)],
  ];
  const fast = layout.instrument.sma_fast[index];
  const slow = layout.instrument.sma_slow[index];
  if (fast !== null) rows.push(["SMA fast", number(fast)]);
  if (slow !== null) rows.push(["SMA slow", number(slow)]);
  if (trade) rows.push([trade.side === "BUY" ? "▲ покупка" : "▼ продажа", `${number(trade.price)} × ${trade.lots}`]);

  tooltip.replaceChildren();
  tooltip.append(el("div", "when", localTime(candle.t)));
  for (const [label, value] of rows) {
    const row = el("div", "row");
    row.append(el("span", null, label), el("span", null, value));
    tooltip.append(row);
  }
  tooltip.classList.remove("hidden");

  const wrap = $("chart-wrap").getBoundingClientRect();
  const left = Math.min(event.clientX - wrap.left + 14, wrap.width - tooltip.offsetWidth - 8);
  const top = Math.min(event.clientY - wrap.top + 14, wrap.height - tooltip.offsetHeight - 8);
  tooltip.style.left = `${Math.max(0, left)}px`;
  tooltip.style.top = `${Math.max(0, top)}px`;
}

/* ---------------------------------------------------------------- таблицы */

function fillTable(id, rows, emptyText) {
  const body = $(id).querySelector("tbody");
  body.replaceChildren();
  if (!rows.length) {
    const row = el("tr", "empty");
    row.append(el("td", null, emptyText));
    row.firstChild.colSpan = $(id).querySelectorAll("thead th").length;
    body.append(row);
    return;
  }
  body.append(...rows);
}

/* ---------------------------------------------------------------- пульт */

const PULT = {
  live: false,          // отвечает ли /api/control
  control: null,        // {trading_enabled, instruments}
};

function pultNote(text, isError = false) {
  const note = $("pult-note");
  note.classList.remove("hidden");
  note.classList.toggle("error", isError);
  note.innerHTML = "";
  if (!isError) {
    const link = el("a", null, "Ход выполнения — во вкладке Actions");
    link.href = ACTIONS_URL;
    link.target = "_blank";
    link.rel = "noopener";
    note.append(document.createTextNode(text + " "), link);
  } else {
    note.textContent = text;
  }
}

async function pultFetch(url, payload) {
  const response = await fetch(url, {
    method: payload ? "POST" : "GET",
    headers: payload ? { "Content-Type": "application/json" } : undefined,
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || !data.ok) {
    throw new Error(data.message || `Сервер пульта ответил ошибкой (${response.status})`);
  }
  return data;
}

async function pultCommand(payload, confirmText) {
  if (confirmText && !window.confirm(confirmText)) return;
  try {
    const data = await pultFetch("/api/command", payload);
    pultNote(data.message);
  } catch (error) {
    pultNote(error.message, true);
  }
}

function renderPultControl() {
  const control = PULT.control;
  const toggle = $("trade-toggle");
  toggle.checked = control.trading_enabled;
  $("trade-state").textContent = control.trading_enabled ? "запущена" : "остановлена";

  const chips = $("instrument-chips");
  chips.replaceChildren();
  const list = control.instruments || state.data.instruments.map((item) => item.id);
  for (const id of list) {
    const chip = el("span", "chip");
    const label = el("span", null, id);
    const remove = el("button", null, "×");
    remove.title = `Убрать ${id} из списка для торговли`;
    remove.addEventListener("click", async () => {
      const remaining = list.filter((other) => other !== id);
      try {
        const data = await pultFetch("/api/control", { instruments: remaining.length ? remaining : [] });
        PULT.control = data.control;
        renderPultControl();
        pultNote(data.message);
      } catch (error) {
        pultNote(error.message, true);
      }
    });
    chip.append(label, remove);
    chips.append(chip);
  }
}

async function initPult() {
  // Позиции: кнопка «Закрыть» появляется только когда пульт жив.
  try {
    const data = await pultFetch("/api/control");
    PULT.live = true;
    PULT.control = data.control;
  } catch {
    PULT.live = false;
  }
  $("pult").classList.toggle("hidden", !PULT.live);
  $("pult-off").classList.toggle("hidden", PULT.live);
  if (!PULT.live) return;

  renderPultControl();

  $("trade-toggle").addEventListener("change", async (event) => {
    const enabled = event.target.checked;
    try {
      const data = await pultFetch("/api/control", { trading_enabled: enabled });
      PULT.control = data.control;
      renderPultControl();
      pultNote(data.message);
    } catch (error) {
      pultNote(error.message, true);
      renderPultControl(); // вернуть реальное состояние
    }
  });

  $("cancel-all").addEventListener("click", () =>
    pultCommand({ command: "cancel-all" }, "Снять все активные заявки счёта?")
  );

  const addInstrument = $("add-instrument");
  const addInstrumentBtn = $("add-instrument-btn");
  const catalog = $("provider-instruments");
  catalog.replaceChildren();
  for (const item of state.data.available_instruments || []) {
    const option = el("option");
    option.value = item.id;
    option.label = `${item.name} · ${item.currency}`;
    catalog.append(option);
  }
  const add = async () => {
    const value = addInstrument.value.trim().toUpperCase();
    if (!value) return;
    const known = (state.data.available_instruments || []).find((item) => item.id === value);
    if (!known) {
      pultNote("Выберите инструмент из списка Т-Инвестиций.", true);
      return;
    }
    const current = PULT.control.instruments || state.data.instruments.map((item) => item.id);
    if (current.includes(value)) {
      pultNote(`${value} уже в списке`, true);
      return;
    }
    try {
      const data = await pultFetch("/api/control", { instruments: [...current, value] });
      PULT.control = data.control;
      renderPultControl();
      pultNote(data.message);
      addInstrument.value = "";
    } catch (error) {
      pultNote(error.message, true);
    }
  };
  addInstrumentBtn.addEventListener("click", add);
  addInstrument.addEventListener("keydown", (event) => {
    if (event.key === "Enter") add();
  });
}

function renderPositions() {
  const data = state.data;
  const positions = data.portfolio.positions.map((position) => {
    const row = el("tr");
    row.append(
      el("td", null, figiName(position.instrument_id, data)),
      el("td", "num", String(position.lots)),
      el("td", "num", position.average_price ? number(position.average_price) : "—")
    );
    const actions = el("td");
    if (PULT.live) {
      const close = el("button", "btn small-btn danger", "Закрыть");
      close.title = `Продать всю позицию ${position.instrument_id} по рынку`;
      close.addEventListener("click", (event) => {
        const figi = event.target.closest("tr").dataset.figi;
        pultCommand(
          { command: "close-position", figi },
          `Закрыть позицию ${position.instrument_id}: продать ${position.lots} лот. по рынку?`
        );
      });
      actions.append(close);
    } else {
      actions.append(el("span", "muted", ""));
    }
    row.dataset.figi = position.instrument_id;
    row.append(actions);
    return row;
  });
  fillTable("positions", positions, "Нет позиций");
}

function renderOrders() {
  const data = state.data;
  const orders = data.portfolio.active_orders.map((order) => {
    const row = el("tr");
    row.append(
      el("td", null, String(order.order_id).slice(0, 8)),
      el("td", null, figiName(order.instrument_id, data)),
      el("td", `side ${order.side.toLowerCase()}`, order.side),
      el("td", "num", `${order.executed_lots} из ${order.requested_lots}`),
      el("td", null, shortStatus(order.status))
    );
    return row;
  });
  fillTable("orders", orders, "Нет активных заявок");
}

function renderTrades() {
  const trades = state.data.trade_history || state.data.instruments.flatMap((instrument) =>
    instrument.trades.map((trade) => ({ ...trade, instrument_id: instrument.id, instrument_name: instrument.name }))
  );
  const rows = trades.map((trade) => {
    const row = el("tr");
    row.append(
      el("td", null, localTime(trade.time)),
      el("td", null, trade.instrument_name || trade.instrument_id),
      el("td", `side ${trade.side.toLowerCase()}`, trade.side),
      el("td", "num", `${trade.executed_lots} из ${trade.lots}`),
      el("td", "num", trade.price ? number(trade.price) : "—"),
      el("td", null, shortStatus(trade.status))
    );
    return row;
  });
  fillTable("trades", rows, "Операций пока нет");
}

function renderNews() {
  const block = state.data.news || { window_hours: 24, items: [] };
  $("news-window").textContent = `${block.window_hours} ч`;
  $("news-note").textContent = block.items.length ? `${block.items.length}` : "нет по инструментам";
  const rows = block.items.map((item) => {
    const tone = item.sentiment ? item.sentiment.class : "NEUTRAL";
    const matched = item.sentiment && item.sentiment.matched.length
      ? " — " + item.sentiment.matched.map(([phrase]) => phrase).join(", ")
      : "";
    const hint = item.sentiment
      ? `оценка ${item.sentiment.value >= 0 ? "+" : ""}${item.sentiment.value.toFixed(1)}${matched}`
      : "не оценено";
    const row = el("tr");
    const title = el("td", "news-title", item.title || "(без заголовка)");
    title.title = hint;
    row.append(
      el("td", null, localTime(item.time)),
      el("td", `tone ${tone}`, tone === "NEUTRAL" ? "—" : tone),
      title,
      el("td", null, item.source || "—")
    );
    if (item.priority) {
      const mark = el("span", "muted", " ★");
      mark.title = "важная новость по версии брокера";
      title.append(mark);
    }
    return row;
  });
  fillTable("news", rows, "Новостей по инструментам за окно нет");
}

/* ---------------------------------------------------------------- каркас */

async function render() {
  renderHeader();
  renderCards();
  renderTabs();
  renderInstrument();
  renderTrades();
  await initPult(); // от него зависит, показывать ли кнопки в позициях
  renderPositions();
  renderOrders();
  renderNews();
}

$("chart").addEventListener("mousemove", onHover);
$("chart").addEventListener("mouseleave", () => $("tooltip").classList.add("hidden"));
window.addEventListener("resize", () => state.data && renderInstrument());
setInterval(updateAgo, AGO_TICK_MS);
setInterval(loadData, REFRESH_MS);
loadData();
