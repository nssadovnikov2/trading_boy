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

const state = { data: null, demo: false, tab: null, layout: null, cursor: null };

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

const STATUS_TEXT = {
  NEW: "новая",
  PARTIALLYFILL: "частично",
  FILL: "исполнена",
  CANCELLED: "отменена",
  REJECTED: "отклонена",
  UNSPECIFIED: "нет данных",
};
const SIDE_TEXT = { BUY: "Покупка", SELL: "Продажа" };
const TONE_TEXT = { POSITIVE: "позитив", NEGATIVE: "негатив", NEUTRAL: "—" };

function shortStatus(status) {
  const key = String(status || "").replace("EXECUTION_REPORT_STATUS_", "");
  return STATUS_TEXT[key] || key || "—";
}

function sideText(side) {
  return SIDE_TEXT[side] || side;
}

// Бумага по FIGI: название и тикер, если дашборд её знает; иначе сам FIGI.
function instrumentOf(figi, data) {
  const known = [...data.instruments, ...(data.available_instruments || [])].find((item) => item.figi === figi);
  if (!known) return { name: null, ticker: figi, currency: "" };
  return { name: known.name, ticker: known.id, currency: (known.currency || "").toUpperCase() };
}

// Валюта бумаги по тикеру (сделки записаны по тикеру, а не по FIGI).
function currencyOfTicker(ticker) {
  const known = [...state.data.instruments, ...(state.data.available_instruments || [])].find((item) => item.id === ticker);
  return known ? (known.currency || "").toUpperCase() : "";
}

// Ячейка инструмента: название, под ним тикер. Без названия — тикер приглушённо.
function instrumentCell(name, ticker) {
  const cell = el("td");
  if (name && name !== ticker) cell.append(el("div", null, name), el("div", "cell-sub", ticker));
  else cell.append(el("span", "muted", ticker));
  return cell;
}

/* ---------------------------------------------------------------- данные */

async function loadData() {
  let response = await fetch("data.json", { cache: "no-store" }).catch(() => null);
  let demo = false;
  if (!response || !response.ok) {
    response = await fetch("data.example.json", { cache: "no-store" }).catch(() => null);
    demo = Boolean(response && response.ok);
  }
  if (!response || !response.ok) {
    $("load-error").classList.remove("hidden");
    if (!state.data) $("loading").textContent = "Данные пока не загрузились.";
    return;
  }
  $("load-error").classList.add("hidden");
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

function ageText(minutes) {
  if (minutes < 1) return "только что";
  if (minutes < 60) return `${minutes} мин назад`;
  return `${Math.floor(minutes / 60)} ч назад`;
}

// Шапка показывает, когда робот последний раз записал данные. Если они старше
// STALE_MS, время краснеет и появляется баннер с объяснением.
function updateAgo() {
  if (!state.data) return;
  const minutes = Math.max(0, Math.round((Date.now() - new Date(state.data.updated_at).getTime()) / 60000));
  const updated = $("updated");
  updated.textContent = `данные на ${localTime(state.data.updated_at)} · ${ageText(minutes)}`;
  updated.title = "Когда робот последний раз обновил данные. Страница перечитывает их сама каждые 5 минут.";
  updated.classList.toggle("down", isStale());
}

function isStale() {
  return Boolean(state.data) && !state.demo && Date.now() - new Date(state.data.updated_at).getTime() > STALE_MS;
}

function renderStale() {
  if (!state.data) return;
  const stale = isStale();
  if (stale) {
    $("stale-text").textContent =
      `Робот не обновлял данные больше двух часов (последний раз — ${localTime(state.data.updated_at)}). ` +
      "Возможно, истёк токен или облако не запускалось.";
  }
  $("stale").classList.toggle("hidden", !stale);
  $("stale").querySelector("a").href = ACTIONS_URL;
  updateAgo();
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

// Вкладки идут за списком пульта сразу, а не за data.json: новый тикер появляется,
// даже если робот ещё ни разу по нему не проходил (тогда график пустой, с пометкой).
function tabInstruments() {
  const data = state.data;
  const list = PULT.live && PULT.control ? PULT.control.instruments : null;
  if (!list) return data.instruments;
  return list.map((id) => {
    const known = data.instruments.find((item) => item.id === id);
    if (known) return known;
    const info = (data.available_instruments || []).find((item) => item.id === id) || {};
    return {
      id,
      name: info.name || id,
      figi: info.figi || null,
      currency: info.currency || "",
      lot: null,
      pending: true,
      last_candle_time: null,
      last_signal: null,
      last_action: "",
      candles: [],
      sma_fast: [],
      sma_slow: [],
      trades: [],
    };
  });
}

function renderTabs() {
  const instruments = tabInstruments();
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
  const instrument = tabInstruments().find((item) => item.id === state.tab);
  if (!instrument) return;
  const note = [];
  if (instrument.pending) note.push("свечи появятся после первого прохода робота");
  else note.push(`лот: ${instrument.lot}`);
  if (instrument.currency) note.push(`валюта: ${instrument.currency.toUpperCase()}`);
  if (instrument.last_signal) note.push(`последний сигнал: ${instrument.last_signal}`);
  if (instrument.last_action) note.push(instrument.last_action);
  $("instrument-note").textContent = note.join(" · ");
  $("legend-fast").textContent = state.data.strategy.fast_period;
  $("legend-slow").textContent = state.data.strategy.slow_period;
  state.cursor = null;
  hideTooltip();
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

  state.layout = { padLeft, padTop, plotW, plotH, candles, instrument };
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

function hideTooltip() {
  state.cursor = null;
  $("tooltip").classList.add("hidden");
}

// Индекс свечи под горизонтальной координатой указателя (мышь или палец).
function candleIndexAt(clientX) {
  const layout = state.layout;
  const box = $("chart").getBoundingClientRect();
  const relativeX = clientX - box.left;
  const n = layout.candles.length;
  return Math.min(n - 1, Math.max(0, Math.floor(((relativeX - layout.padLeft) / layout.plotW) * n)));
}

// Показывает подсказку по свече: index — номер свечи, (clientX, clientY) — точка привязки.
function showTooltip(index, clientX, clientY) {
  const layout = state.layout;
  const tooltip = $("tooltip");
  if (!layout) {
    hideTooltip();
    return;
  }
  const n = layout.candles.length;
  index = Math.min(n - 1, Math.max(0, index));
  state.cursor = index;
  const candle = layout.candles[index];
  $("chart").setAttribute("aria-label", `Свеча ${localTime(candle.t)}: открытие ${number(candle.o)}, закрытие ${number(candle.c)}`);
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
  const left = Math.min(clientX - wrap.left + 14, wrap.width - tooltip.offsetWidth - 8);
  const top = Math.min(clientY - wrap.top + 14, wrap.height - tooltip.offsetHeight - 8);
  tooltip.style.left = `${Math.max(0, left)}px`;
  tooltip.style.top = `${Math.max(0, top)}px`;
}

// Клавиатура: стрелки двигают подсказку по свечам, Esc скрывает.
function showCandleFromKeyboard(index) {
  const layout = state.layout;
  if (!layout) return;
  const n = layout.candles.length;
  const clamped = Math.min(n - 1, Math.max(0, index));
  const box = $("chart").getBoundingClientRect();
  const clientX = box.left + layout.padLeft + ((clamped + 0.5) * layout.plotW) / n;
  const clientY = box.top + layout.padTop;
  showTooltip(clamped, clientX, clientY);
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
  bound: false,         // обработчики вешаются один раз, а не при каждом обновлении данных
};

const COMBO_LIMIT = 50; // сколько подсказок показывать в выпадающем списке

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

const PULT_HOLD_MS = 60 * 1000; // команда выполняется в Actions около минуты — кнопку держим занятой

// Пока идёт запрос пульта, все его кнопки заблокированы: двойной клик не шлёт второй раз.
async function runPult(task) {
  const controls = [...document.querySelectorAll("#pult button, #pult input, #positions button")];
  controls.forEach((control) => { control.disabled = true; });
  try {
    return await task();
  } finally {
    controls.forEach((control) => { control.disabled = false; });
  }
}

function holdButton(button, label) {
  const original = button.textContent;
  button.disabled = true;
  button.textContent = label;
  setTimeout(() => {
    button.disabled = false;
    button.textContent = original;
  }, PULT_HOLD_MS);
}

async function pultCommand(payload, confirmText, button) {
  if (confirmText && !window.confirm(confirmText)) return;
  const sent = await runPult(async () => {
    try {
      const data = await pultFetch("/api/command", payload);
      pultNote(data.message);
      return true;
    } catch (error) {
      pultNote(error.message, true);
      return false;
    }
  });
  if (sent && button) holdButton(button, "Отправлено…");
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
      if (list.length === 1) {
        pultNote("Нельзя убрать последний инструмент: пустой список означает «как в конфиге».", true);
        return;
      }
      const holding = state.data.portfolio.positions.some((item) => instrumentOf(item.instrument_id, state.data).ticker === id)
        ? `\n\nПозиция ${id} открыта: робот её не закроет. Закройте её кнопкой «Закрыть» в таблице позиций.`
        : "";
      if (!window.confirm(`Убрать ${id} из списка для торговли?\n\nРобот перестанет торговать этим инструментом.${holding}`)) return;
      const remaining = list.filter((other) => other !== id);
      await runPult(async () => {
        try {
          const data = await pultFetch("/api/control", { instruments: remaining });
          PULT.control = data.control;
          renderPultControl();
          renderTabs();
          renderInstrument();
          pultNote(data.message);
        } catch (error) {
          pultNote(error.message, true);
        }
      });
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
  // Публичная копия (GitHub Pages) управлять не может: блок про локальный запуск там ни к чему.
  const local = ["localhost", "127.0.0.1"].includes(location.hostname);
  $("pult").classList.toggle("hidden", !PULT.live);
  $("pult-off").classList.toggle("hidden", PULT.live || !local);
  if (!PULT.live) return;

  renderPultControl();
  if (!PULT.bound) {
    PULT.bound = true;
    bindPult();
  }
}

function activeInstruments() {
  return PULT.control.instruments || state.data.instruments.map((item) => item.id);
}

function bindPult() {
  $("trade-toggle").addEventListener("change", async (event) => {
    const enabled = event.target.checked;
    // Остановка безопасна, поэтому подтверждаем только включение на реальном счёте.
    if (enabled && state.data.mode === "real" &&
        !window.confirm("Включить автономную торговлю на РЕАЛЬНОМ счёте?\n\nРобот начнёт открывать сделки на следующей закрытой свече.")) {
      renderPultControl();
      return;
    }
    await runPult(async () => {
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
  });

  const cancelAll = $("cancel-all");
  cancelAll.addEventListener("click", () => {
    const count = state.data.portfolio.active_orders.length;
    const text = count
      ? `Снять все активные заявки на счёте (сейчас: ${count})?\n\nПозиции не изменятся.`
      : "В последних данных активных заявок нет. Всё равно отправить команду снятия?";
    pultCommand({ command: "cancel-all" }, text, cancelAll);
  });

  const addInstrument = $("add-instrument");
  const add = async () => {
    const query = addInstrument.value.trim();
    if (!query) return;
    const instrument = resolveInstrument(query);
    if (!instrument) return;
    const current = activeInstruments();
    if (current.includes(instrument.id)) {
      pultNote(`${instrument.id} уже в списке`, true);
      return;
    }
    try {
      const data = await pultFetch("/api/control", { instruments: [...current, instrument.id] });
      PULT.control = data.control;
      renderPultControl();
      state.tab = instrument.id;
      renderTabs();
      renderInstrument();
      pultNote(data.message);
      addInstrument.value = "";
    } catch (error) {
      pultNote(error.message, true);
    }
  };
  $("add-instrument-btn").addEventListener("click", add);
  bindInstrumentPicker(add);
}

/* ---------------------------------------------------------------- выбор инструмента */

function catalog() {
  return (state.data && state.data.available_instruments) || [];
}

// Поиск по тикеру и названию. Сначала совпадения по началу тикера, затем по началу названия.
function matchInstruments(query, limit = COMBO_LIMIT) {
  const q = query.trim().toLowerCase();
  if (!q) return catalog().slice(0, limit);
  return catalog()
    .map((item) => {
      const id = item.id.toLowerCase();
      const name = item.name.toLowerCase();
      let rank = -1;
      if (id.startsWith(q)) rank = 0;
      else if (name.startsWith(q)) rank = 1;
      else if (id.includes(q) || name.includes(q)) rank = 2;
      return { item, rank };
    })
    .filter((entry) => entry.rank >= 0)
    .sort((a, b) => a.rank - b.rank)
    .slice(0, limit)
    .map((entry) => entry.item);
}

// Превращает текст поля в один инструмент: точный ticker_class, однозначный тикер
// или единственная подсказка. Иначе — понятное сообщение, что уточнить.
function resolveInstrument(query) {
  if (!catalog().length) {
    pultNote("Список инструментов ещё не загружен — появится после следующего обновления данных роботом.", true);
    return null;
  }
  const q = query.trim().toUpperCase();
  const unique = (list) => (list.length === 1 ? list[0] : null);
  const found =
    unique(catalog().filter((item) => item.id === q)) ||
    unique(catalog().filter((item) => item.id.split("_")[0] === q)) ||
    unique(matchInstruments(query, Infinity));
  if (found) return found;
  const candidates = matchInstruments(query, Infinity);
  pultNote(
    candidates.length
      ? "Уточните инструмент: выберите его из подсказок."
      : "Такого инструмента нет в списке Т-Инвестиций.",
    true
  );
  return null;
}

function bindInstrumentPicker(onAdd) {
  const input = $("add-instrument");
  const list = $("add-options");
  let matches = [];
  let active = -1;

  const isOpen = () => !list.classList.contains("hidden");

  function close() {
    list.classList.add("hidden");
    input.setAttribute("aria-expanded", "false");
    active = -1;
  }

  function highlight(index) {
    active = index;
    [...list.querySelectorAll(".combo-option")].forEach((node, i) => {
      node.classList.toggle("active", i === index);
      if (i === index) node.scrollIntoView({ block: "nearest" });
    });
  }

  function choose(index) {
    const item = matches[index];
    if (!item) return;
    input.value = item.id;
    close();
  }

  function render() {
    const query = input.value;
    matches = matchInstruments(query);
    const held = new Set(activeInstruments());
    list.replaceChildren();
    if (!catalog().length) {
      list.append(el("li", "combo-empty", "Список инструментов ещё не загружен роботом"));
    } else if (!matches.length) {
      list.append(el("li", "combo-empty", "Ничего не найдено"));
    }
    matches.forEach((item, index) => {
      const option = el("li", "combo-option");
      option.setAttribute("role", "option");
      option.append(el("b", null, item.id), el("span", "name", `${item.name} · ${item.currency}`));
      if (held.has(item.id)) option.append(el("span", "tag", "в списке"));
      option.addEventListener("mousedown", (event) => {
        event.preventDefault(); // не даём полю потерять фокус раньше клика
        choose(index);
      });
      list.append(option);
    });
    list.classList.remove("hidden");
    input.setAttribute("aria-expanded", "true");
    highlight(matches.length ? 0 : -1);
  }

  input.addEventListener("focus", render);
  input.addEventListener("input", render);
  input.addEventListener("blur", close);
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen()) return render();
      if (!matches.length) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      highlight((active + step + matches.length) % matches.length);
    } else if (event.key === "Escape") {
      close();
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (isOpen() && active >= 0) {
        choose(active);
      } else {
        close();
        onAdd();
      }
    }
  });
}

function renderPositions() {
  const data = state.data;
  const positions = data.portfolio.positions.map((position) => {
    const info = instrumentOf(position.instrument_id, data);
    const row = el("tr");
    row.append(
      instrumentCell(info.name, info.ticker),
      el("td", "num", String(position.lots)),
      el("td", "num", position.average_price ? moneyText(position.average_price, info.currency) : "—")
    );
    const actions = el("td");
    if (PULT.live) {
      const close = el("button", "btn small-btn danger", "Закрыть");
      close.title = `Продать всю позицию ${info.name || info.ticker} по рынку`;
      close.addEventListener("click", (event) => {
        const figi = event.target.closest("tr").dataset.figi;
        pultCommand(
          { command: "close-position", figi },
          `Закрыть позицию ${info.name || info.ticker}?\n\nБудет продано ${position.lots} лот. по рынку — цена исполнения может отличаться от последней свечи.`,
          close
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
    const info = instrumentOf(order.instrument_id, data);
    const row = el("tr");
    row.title = `Номер заявки: ${order.order_id}`;
    row.append(
      instrumentCell(info.name, info.ticker),
      el("td", `side ${order.side.toLowerCase()}`, sideText(order.side)),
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
      instrumentCell(trade.instrument_name, trade.instrument_id),
      el("td", `side ${trade.side.toLowerCase()}`, sideText(trade.side)),
      el("td", "num", `${trade.executed_lots} из ${trade.lots}`),
      el("td", "num", trade.price ? moneyText(trade.price, currencyOfTicker(trade.instrument_id)) : "—"),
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
    const row = el("tr");
    const title = el("td", null);
    title.append(el("div", null, item.title || "(без заголовка)"));
    if (item.sentiment) {
      const score = `${item.sentiment.value >= 0 ? "+" : ""}${item.sentiment.value.toFixed(1)}`;
      const matched = item.sentiment.matched.map(([phrase]) => phrase);
      title.append(el("div", "cell-sub", matched.length ? `оценка ${score}: ${matched.join(", ")}` : `оценка ${score}`));
    }
    if (item.priority) title.querySelector("div").append(" ", el("span", "tag", "важная"));
    row.append(
      el("td", null, localTime(item.time)),
      el("td", `tone ${tone}`, TONE_TEXT[tone] || "—"),
      title,
      el("td", null, item.source || "—")
    );
    return row;
  });
  fillTable("news", rows, "Новостей по инструментам за окно нет");
}

/* ---------------------------------------------------------------- каркас */

async function render() {
  $("loading").classList.add("hidden");
  renderHeader();
  renderCards();
  renderTabs();
  renderInstrument();
  renderTrades();
  await initPult(); // от него зависит, показывать ли кнопки в позициях
  renderTabs(); // список вкладок берётся из пульта, он известен только после initPult
  renderInstrument();
  renderPositions();
  renderOrders();
  renderNews();
}

// Pointer events работают и мышью, и пальцем. Для касания подсказка гаснет, когда палец отпущен.
const chart = $("chart");
const onPointer = (event) => {
  if (state.layout) showTooltip(candleIndexAt(event.clientX), event.clientX, event.clientY);
};
chart.addEventListener("pointerdown", onPointer);
chart.addEventListener("pointermove", onPointer);
chart.addEventListener("pointerleave", hideTooltip);
chart.addEventListener("pointercancel", hideTooltip);
chart.addEventListener("pointerup", (event) => {
  if (event.pointerType !== "mouse") hideTooltip();
});
chart.addEventListener("keydown", (event) => {
  const layout = state.layout;
  if (event.key === "Escape") {
    hideTooltip();
    return;
  }
  if (!layout) return;
  const n = layout.candles.length;
  const current = state.cursor ?? n - 1;
  const moves = { ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: n - 1 };
  if (!(event.key in moves)) return;
  event.preventDefault();
  showCandleFromKeyboard(moves[event.key]);
});
chart.addEventListener("blur", hideTooltip);
window.addEventListener("resize", () => state.data && renderInstrument());
setInterval(updateAgo, AGO_TICK_MS);
setInterval(loadData, REFRESH_MS);
loadData();
