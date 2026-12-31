"use strict";

const byId = id => document.getElementById(id);
const priceFormat = new Intl.NumberFormat("id-ID", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const dateFormat = new Intl.DateTimeFormat("id-ID", {
    day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
    hourCycle: "h23", timeZone: "Asia/Makassar",
});
const clockFormat = new Intl.DateTimeFormat("id-ID", {
    hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Makassar",
});
const orderedFrames = [["1h", "H1"], ["15m", "M15"], ["5m", "M5"], ["1m", "M1"]];
const profileSpecs = {
    sniper: {focus: ["1h", "15m", "5m", "1m"], note: "Sniper: H1/M15 konteks, M5 setup, M1 pemicu. Keputusan tetap mengikuti engine entry yang sama."},
    scalping: {focus: ["15m", "5m", "1m"], note: "Scalping: jalur continuation dan riset S/R M15 dengan rejection candle M1. Kandidat S/R tetap simulasi, order OFF."},
    intraday: {focus: ["1h", "15m", "5m"], note: "Day trade: sorot H1/M15 dan M5. Ini belum memakai aturan entry day trade terpisah; status tetap dari engine entry saat ini."},
    swing: {focus: [], note: "Swing belum dapat dinilai: feed saat ini hanya menyediakan H1/M15/M5/M1, belum H4 dan D1."},
    position: {focus: [], note: "Daily/position belum dapat dinilai: feed D1/H4/W1 belum tersedia."},
};
let snapshot = null;
let xauSnapshot = null;
let runtime = null;
let asking = false;
let refreshing = false;
let publishVersion = 0;
let activeOfficeRole = "data";
let latestScalpResearch = null;
let proactiveReviews = null;
const officeChats = Object.create(null);
const officePairRoles = new Set(["entry", "zone"]);
let marketPagerIndex = 0;
const officeRoles = {
    data: {name: "Bianca · Spesialis Data Pasar", title: "Data BTC/USD", focus: "kualitas feed, harga, pergerakan dan waktu candle"},
    xau: {name: "Xavier · Spesialis Emas", title: "Data XAU/USD", focus: "harga emas dari MT5, zona, dan konfirmasi setup"},
    zone: {name: "Analis Zona", title: "Laporan Zona Harga", focus: "zona pantau, invalidasi, konfluensi timeframe dan ruang risiko"},
    entry: {name: "Pemeriksa Entry", title: "Laporan Kelayakan Setup", focus: "setup M5, pemicu M1, alasan tunggu/skip dan rencana yang tersedia"},
    qwen: {name: "Asisten Riset", title: "Gwen", focus: "menjelaskan bukti riset dan data instrumen yang dipilih"},
};

function set(id, value) {
    byId(id).textContent = value;
}

function chip(id, content, tone = "") {
    const badge = byId(id);
    badge.textContent = content;
    badge.className = tone ? "chip " + tone : "chip";
}

function timeLabel(value, short = false) {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "—" : (short ? clockFormat : dateFormat).format(date);
}

function price(value) {
    return Number.isFinite(value) ? priceFormat.format(value) : "—";
}

function setRoomFeed(pair, snapshotValue, error) {
    const xau = pair === "xau";
    const prefix = xau ? "Data XAU/USD · " : "Data BTC/USD · ";
    const time = timeLabel(snapshotValue?.asof_utc, true);
    let status = error ? "feed tidak tersedia" : "memuat";
    if (snapshotValue && time !== "—") {
        const quality = xau && snapshotValue.data_status !== "OK" ? "cek feed" : "selesai";
        status = quality + " · " + time + " WITA";
    }
    set("room-feed-" + pair, prefix + status);
}

function zoneReviewStatus(value, hasError = false) {
    const review = value?.review;
    if (hasError || (value?.data_status && value.data_status !== "OK") ||
        review?.reason_codes?.includes("MISSING_OR_STALE_DATA")) {
        return {label: "Cek data", state: "error", tone: "hold"};
    }
    switch (review?.decision) {
    case "CANDIDATE": return {label: "Kandidat riset", state: "candidate", tone: "pass"};
    case "WAIT": return {label: "Menunggu", state: "wait", tone: "wait"};
    case "SKIP": return {label: "Dilewati", state: "skip", tone: "hold"};
    default: return {label: "Memuat", state: "loading", tone: "wait"};
    }
}

function setBoardSetup(pair, value, error) {
    const board = byId("board-setup-" + pair);
    const status = zoneReviewStatus(value, Boolean(error));
    board.dataset.status = status.state;
    board.textContent = status.state === "candidate" ? "Kandidat" : status.label;
    const review = value?.review;
    const direction = review?.direction === "UP" ? "Naik" : review?.direction === "DOWN" ? "Turun" : "";
    const context = status.state === "error" ? "Feed perlu dicek" :
        review?.entry_zone ? "Zona M5" + (direction ? " · " + direction : "") :
        value?.asof_utc ? timeLabel(value.asof_utc, true) + " WITA" : "Riset zona";
    set("board-context-" + pair, context);
    board.title = value?.reason_labels?.join(" ") || (error ? "Data terbaru belum bisa dibaca." : "");
}

function updateMarketPager(track) {
    const first = track.firstElementChild.offsetLeft;
    const index = Array.from(track.children).findIndex(card =>
        Math.abs(card.offsetLeft - first - track.scrollLeft) < card.offsetWidth / 2);
    if (index >= 0) marketPagerIndex = index;
    for (const [i, slide] of Array.from(track.children).entries()) {
        const card = slide.firstElementChild;
        const current = i === marketPagerIndex;
        card.tabIndex = current ? 0 : -1;
        card.setAttribute("aria-current", String(current));
    }
    byId("market-pager-prev").setAttribute("aria-disabled", String(marketPagerIndex === 0));
    byId("market-pager-next").setAttribute("aria-disabled", String(marketPagerIndex === track.childElementCount - 1));
}

function initMarketPager() {
    const track = byId("market-pager-track");
    function move(step) {
        const index = Math.max(0, Math.min(marketPagerIndex + step, track.childElementCount - 1));
        track.scrollLeft = track.children[index].offsetLeft - track.firstElementChild.offsetLeft;
        updateMarketPager(track);
    }
    byId("market-pager-prev").addEventListener("click", () => move(-1));
    byId("market-pager-next").addEventListener("click", () => move(1));
    track.addEventListener("keydown", event => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        move(event.key === "ArrowLeft" ? -1 : 1);
        track.children[marketPagerIndex].firstElementChild.focus({preventScroll: true});
    });
    track.addEventListener("scroll", () => updateMarketPager(track), {passive: true});
    track.addEventListener("click", event => {
        const card = event.target.closest("[data-zone-pair]");
        if (card) openOfficeReport("zone", card.dataset.zonePair);
    });
    updateMarketPager(track);
}

function framesLabel(values) {
    if (!values?.length) return "Tidak ada";
    return orderedFrames.filter(([key]) => values.includes(key)).map(([, name]) => name).join(", ");
}

function evidence(event, fallback) {
    return event ? event.type + " · " + timeLabel(event.confirmed_at_utc, true) : fallback;
}

function renderSnapshot(value, error) {
    snapshot = value;
    setRoomFeed("btc", value, error);
    setBoardSetup("btc", value, error);
    const review = value?.review;
    const zone = review?.entry_zone;
    const invalidation = review?.invalidation;
    const asof = byId("asof");
    asof.textContent = value ? timeLabel(value.asof_utc) + " WITA" : "Data belum tersedia";
    if (value) asof.dateTime = value.asof_utc;
    else asof.removeAttribute("datetime");
    const notice = byId("market-error");
    notice.hidden = !error;
    notice.textContent = error ? "Data terbaru tidak tersedia. " + error : "";
    chip("feed-status", value ? "Tervalidasi" : (error ? "Tidak tersedia" : "Memuat"),
        value ? "good" : (error ? "fail" : ""));
    set("price", value ? price(value.closed_price) + " USD" : "—");
    const closes = value?.closes || [];
    const movement = byId("movement");
    const change = closes.length > 1 ? (closes.at(-1)[1] / closes[0][1] - 1) * 100 : null;
    movement.className = "movement" + (change > 0 ? " up" : (change < 0 ? " down" : ""));
    movement.textContent = change === null ? "" :
        (change > 0 ? "+" : "") + priceFormat.format(change) + "% · " + (closes.length - 1) + " mnt";
    const frameCells = byId("frames").querySelectorAll("dd");
    orderedFrames.forEach(([key], i) => {
        const frame = value?.timeframes[key];
        frameCells[i].textContent = timeLabel(frame?.closed_through_utc, true);
        frameCells[i].title = frame ? frame.bars + " candle tertutup" : "";
    });
    chip("bias", zone?.bias || "—", zone ? "info" : "");
    set("zone-range", zone ? price(zone.lower) + " – " + price(zone.upper) : "—");
    set("zone-type", zone ? zone.type.replaceAll("_", " ") + " · USD" :
        (value ? "Belum ada zona pada laporan" : "Menunggu analisis"));
    set("invalidation", invalidation ? "Close " +
        (invalidation.type === "close_below" ? "< " : invalidation.type === "close_above" ? "> " : "· ") +
        price(invalidation.price) : "—");
    set("aligned", review?.confluence ? framesLabel(review.confluence.aligned_timeframes) : "—");
    set("conflict", review?.confluence ? framesLabel(review.confluence.conflicting_timeframes) : "—");
    const rrConfirmed = review?.decision === "CANDIDATE" && review?.setup && review?.trigger;
    set("rr", rrConfirmed && review?.quality ? price(review.quality.worst_edge_rr_before_costs) :
        (review ? "Belum dinilai · setup belum sah" : "—"));
    const decision = review?.decision || (error ? "SKIP" : "—");
    chip("decision", decision, decision === "SKIP" ? "warn" : (decision === "CANDIDATE" ? "good" : ""));
    set("reason", value?.reason_labels.join(" ") || (error ? "Data baru gagal diverifikasi." : "Menunggu analisis."));
    set("setup", evidence(review?.setup, review ? "Belum terkonfirmasi" : "—"));
    set("trigger", evidence(review?.trigger, review ?
        (review.trigger_required?.types?.join(" / ") || "Belum terkonfirmasi") : "—"));
    set("expires", timeLabel(review?.expires_utc));
    renderM1Scan("btc", value?.m1_scan);
    renderProfile();
    drawChart();
    if (activeOfficeRole === "zone" && byId("office-question-symbol").value === "BTC/USD") {
        refreshOpenOfficeReport();
    }
}

function renderProfile() {
    const selector = byId("analysis-profile");
    if (!selector) return;
    const profile = profileSpecs[selector.value] || profileSpecs.sniper;
    set("profile-note", profile.note);
    const focused = new Set(profile.focus);
    document.querySelectorAll("#frames > div").forEach(cell => {
        const label = cell.querySelector("dt")?.textContent;
        const key = orderedFrames.find(([, frameLabel]) => frameLabel === label)?.[0];
        cell.classList.toggle("frame-focused", focused.has(key));
    });
}

function renderM1Scan(asset, scan) {
    const stateNames = {
        BREAKOUT_UP: ["Breakout atas", "warn"],
        BREAKOUT_DOWN: ["Breakout bawah", "warn"],
        SWEEP_LOW_RECLAIM: ["Sweep low · reclaim", "info"],
        SWEEP_HIGH_REJECT: ["Sweep high · reject", "info"],
        NO_NEW_EVENT: ["Belum ada tanda baru", ""],
        INSUFFICIENT: ["Data belum cukup", "warn"],
    };
    const [label, tone] = stateNames[scan?.state] || ["Tidak tersedia", "fail"];
    chip("m1-" + asset + "-state", label, tone);
    set("m1-" + asset + "-summary", scan?.summary || "Riwayat candle tertutup belum tersedia.");
    set("m1-" + asset + "-count", Number.isFinite(scan?.events_60) ? scan.events_60 + " tanda" : "—");
    set("m1-" + asset + "-range", Number.isFinite(scan?.range_low) && Number.isFinite(scan?.range_high) ?
        price(scan.range_low) + " – " + price(scan.range_high) + " USD" : "—");
    set("m1-" + asset + "-time", timeLabel(scan?.last_bar_utc, true) + " WITA");
}

function drawChart(canvas = byId("chart"), placeholder = byId("chart-empty")) {
    const {width, height} = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    const points = snapshot?.closes || [];
    placeholder.hidden = points.length > 1;
    if (points.length < 2 || width < 90) return;
    const closes = points.map(point => point[1]);
    const min = Math.min(...closes), max = Math.max(...closes);
    const padding = Math.max((max - min) * .12, .05);
    const floor = min - padding, ceil = max + padding;
    const left = 4, right = width - 65, top = 7, bottom = height - 19;
    const y = value => bottom - (value - floor) * (bottom - top) / (ceil - floor);
    const x = index => left + index * (right - left) / (points.length - 1);
    ctx.font = "10px system-ui";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 3; i++) {
        const yy = top + i * (bottom - top) / 3;
        ctx.strokeStyle = "#ecebe6";
        ctx.beginPath(); ctx.moveTo(left, yy); ctx.lineTo(right, yy); ctx.stroke();
        ctx.fillStyle = "#62656e";
        ctx.fillText(price(ceil - i * (ceil - floor) / 3), right + 6, yy + 3);
    }
    const zone = snapshot.review?.entry_zone;
    if (zone && zone.upper >= floor && zone.lower <= ceil) {
        const upper = y(Math.min(zone.upper, ceil));
        const lower = y(Math.max(zone.lower, floor));
        ctx.fillStyle = "#e5dcff9e";
        ctx.fillRect(left, upper, right - left, Math.max(1, lower - upper));
    }
    ctx.beginPath();
    closes.forEach((value, index) => (index ? ctx.lineTo(x(index), y(value)) : ctx.moveTo(x(index), y(value))));
    ctx.strokeStyle = "#18785a";
    ctx.lineWidth = 1.65;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(right, y(closes.at(-1)), 3.1, 0, 2 * Math.PI);
    ctx.fillStyle = "#18785a";
    ctx.fill();
    ctx.fillStyle = "#62656e";
    ctx.fillText(timeLabel(points[0][0], true), left, height - 4);
    ctx.fillText(timeLabel(points.at(-1)[0], true), right - 28, height - 4);
}

function systemStatus(id, value, ready) {
    const node = byId(id);
    node.textContent = value;
    node.className = ready ? "ready" : "attention";
}

function renderRuntime() {
    const online = runtime?.ollama === "ONLINE";
    systemStatus("system-ollama", online ? "Aktif · " + (runtime.ollama_version || "lokal") :
        (runtime?.ollama === "DEGRADED" ? "Aktif · status model gagal" : "Offline"), online);
    const working = asking || runtime?.answering;
    const ready = online && runtime?.model_installed;
    systemStatus("system-qwen", working ? "Sedang menjawab" : ready ?
        (runtime.model_loaded ? "Dimuat · siaga" : "Siap · belum dimuat") : "Belum siap", working || ready);
    if (asking || runtime?.answering) chip("qwen-status", "Sedang menjawab", "info");
    else if (!runtime || runtime.ollama === "OFFLINE") chip("qwen-status", "Offline", "fail");
    else if (!runtime.model_installed) chip("qwen-status", "Model belum siap", "warn");
    else chip("qwen-status", runtime.model_loaded ? "Dimuat" : "Siap", "good");
    set("qwen-model", runtime?.model ?
        runtime.model + " · Ollama " + (runtime.ollama_version || "lokal") : "Ollama lokal");
}

async function api(path, options) {
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) {
        const error = new Error(result.error || "Server lokal tidak merespons.");
        error.decision = result.decision;
        throw error;
    }
    return result;
}

async function refreshRuntime() {
    try { runtime = await api("/api/runtime"); }
    catch { runtime = null; }
    renderRuntime();
}

function sourceBadge(node, state) {
    const names = {
        ALIGNED: ["Sejajar", "ok"], BAR_MISMATCH: ["Bar beda", "warn"],
        OK: ["Segar", "ok"], PRICE_CHECK: ["Spot check", "ok"],
        STALE: ["Stale", "fail"], FUTURE: ["Future", "fail"],
        MISSING: ["Kosong", "fail"], TIME_MISMATCH: ["Waktu beda", "warn"],
        PARTIAL: ["Parsial", "warn"], PUBLIC_STALE: ["Spot stale", "fail"],
        MISSING_BROKER_M1: ["M1 broker kosong", "fail"],
    };
    const [label, tone] = names[state] || [state || "Tidak tersedia", "fail"];
    node.textContent = label;
    node.className = "source-state " + tone;
}

function signed(value) {
    return Number.isFinite(value) ? (value > 0 ? "+" : "") + priceFormat.format(value) : "—";
}

function renderSources(value, error) {
    const notice = byId("source-error");
    notice.hidden = !error;
    notice.textContent = error ? "Perbandingan sumber belum tersedia. " + error : "";
    chip("source-status", value ? "Read-only" : (error ? "Tidak tersedia" : "Memuat"),
        value ? "info" : (error ? "fail" : ""));
    set("source-updated", value ? "Diperbarui " + timeLabel(value.generated_at_utc) + " WITA" :
        (error ? "Menunggu dua feed bisa dibaca." : "Membandingkan candle broker tertutup dengan referensi publik."));
    if (!value) {
        for (const tf of ["M1", "M5", "M15", "H1"]) {
            sourceBadge(byId("src-btc-" + tf + "-state"), "MISSING");
            set("src-btc-" + tf + "-broker", "—");
            set("src-btc-" + tf + "-public", "—");
            set("src-btc-" + tf + "-delta", "—");
        }
        sourceBadge(byId("src-xau-state"), "MISSING_BROKER_M1");
        for (const id of ["src-xau-broker", "src-xau-public", "src-xau-delta", "src-xau-age", "src-xau-time-delta"])
            set(id, "—");
        set("src-xau-times", "Timestamp feed belum tersedia.");
        return;
    }
    for (const row of value?.btc_usd?.timeframes || []) {
        const tf = row.timeframe;
        sourceBadge(byId("src-btc-" + tf + "-state"), row.state);
        set("src-btc-" + tf + "-broker", price(row.broker_close));
        set("src-btc-" + tf + "-public", price(row.public_close));
        set("src-btc-" + tf + "-delta", Number.isFinite(row.close_delta_bps) ? signed(row.close_delta_bps) + " bps" : "—");
    }
    const xau = value?.xau_usd;
    if (xau) {
        sourceBadge(byId("src-xau-state"), xau.state);
        set("src-xau-broker", price(xau.broker_close));
        set("src-xau-public", price(xau.public?.price));
        set("src-xau-delta", Number.isFinite(xau.close_to_spot_delta_bps) ? signed(xau.close_to_spot_delta_bps) + " bps" : "—");
        set("src-xau-age", Number.isFinite(xau.public?.age_seconds) ? priceFormat.format(xau.public.age_seconds) + " dtk" : "—");
        set("src-xau-time-delta", Number.isFinite(xau.timestamp_difference_seconds) ? priceFormat.format(xau.timestamp_difference_seconds) + " dtk" : "—");
        set("src-xau-times", "Close broker " + timeLabel(xau.broker_bar_close_utc) + " WITA · spot " + timeLabel(xau.public?.updated_at_utc) + " WITA");
    }
}

function drawXauChart(points, canvas = byId("xau-chart"), placeholder = byId("xau-chart-empty")) {
    const {width, height} = canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    placeholder.hidden = points.length > 1;
    if (points.length < 2 || width < 90) return;
    const values = points.map(point => Number(point[1]));
    const min = Math.min(...values), max = Math.max(...values);
    const pad = Math.max((max - min) * .12, .01);
    const left = 4, right = width - 62, top = 8, bottom = height - 16;
    const y = value => bottom - (value - min + pad) * (bottom - top) / (max - min + pad * 2);
    const x = index => left + index * (right - left) / (values.length - 1);
    ctx.strokeStyle = "#ecebe6"; ctx.lineWidth = 1;
    for (let i = 0; i <= 2; i++) {
        const yy = top + i * (bottom - top) / 2;
        ctx.beginPath(); ctx.moveTo(left, yy); ctx.lineTo(right, yy); ctx.stroke();
        ctx.fillStyle = "#62656e"; ctx.font = "10px system-ui";
        ctx.fillText(price(max + pad - i * (max - min + pad * 2) / 2), right + 6, yy + 3);
    }
    ctx.beginPath();
    values.forEach((value, index) => index ? ctx.lineTo(x(index), y(value)) : ctx.moveTo(x(index), y(value)));
    ctx.strokeStyle = values.at(-1) >= values[0] ? "#18785a" : "#a23e38";
    ctx.lineWidth = 1.7; ctx.stroke();
    ctx.fillStyle = ctx.strokeStyle; ctx.beginPath(); ctx.arc(right, y(values.at(-1)), 3, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#62656e"; ctx.font = "10px system-ui";
    ctx.fillText(timeLabel(points[0][0], true), left, height - 2);
    ctx.fillText(timeLabel(points.at(-1)[0], true), right - 28, height - 2);
}

function renderXauAnalysis(value, error) {
    xauSnapshot = value;
    setRoomFeed("xau", value, error);
    setBoardSetup("xau", value, error);
    const notice = byId("xau-analysis-error");
    notice.hidden = !error;
    notice.textContent = error ? "Analisis XAU/USD belum tersedia. " + error : "";
    const review = value?.review;
    const zone = review?.entry_zone;
    const invalidation = review?.invalidation;
    chip("xau-analysis-status", value ? (value.data_status === "OK" ? "Data tertutup" : "Cek kualitas data") :
        (error ? "Belum tersedia" : "Memuat"), value ? (value.data_status === "OK" ? "good" : "warn") : (error ? "fail" : ""));
    set("xau-asof", value ? "Broker " + value.broker_symbol + " · data " + timeLabel(value.asof_utc) + " WITA" :
        "BTC/USD tetap dianalisis terpisah · menunggu feed XAUUSD");
    set("xau-price", value && Number.isFinite(value.closed_price) ? price(value.closed_price) : "—");
    set("xau-state", value?.market_state?.state?.replaceAll("_", " ") || "—");
    set("xau-bias", "Bias H1 " + (value?.bias?.h1 || "—"));
    const decision = review?.decision || "—";
    chip("xau-decision", decision, decision === "CANDIDATE" ? "good" : (value ? "warn" : ""));
    set("xau-zone", zone ? price(zone.lower) + " – " + price(zone.upper) + " USD" : "Belum ada zona");
    set("xau-zone-type", zone?.type?.replaceAll("_", " ") || "Belum ada zona");
    set("xau-invalidation", invalidation ? price(invalidation.price) + " USD" : "—");
    set("xau-aligned", review?.confluence ? framesLabel(review.confluence.aligned_timeframes) : "—");
    set("xau-conflict", review?.confluence ? framesLabel(review.confluence.conflicting_timeframes) : "—");
    const rrConfirmed = review?.decision === "CANDIDATE" && review?.setup && review?.trigger;
    set("xau-rr", rrConfirmed && review?.quality ? price(review.quality.worst_edge_rr_before_costs) :
        (review ? "Belum dinilai · setup belum sah" : "—"));
    set("xau-setup", evidence(review?.setup, review ? "Belum terkonfirmasi" : "—"));
    set("xau-trigger", evidence(review?.trigger, review ? (review.trigger_required?.types?.join(" / ") || "Belum terkonfirmasi") : "—"));
    set("xau-reason", value ? (value.reason_labels.join(" ") || "Belum ada alasan tambahan.") :
        (error ? "Pastikan exporter berjalan pada chart XAUUSD dan mengirim riwayat candle." :
            "Analisis akan memakai candle broker yang sudah tertutup. Data XAU tetap terpisah dari BTC/USD."));
    drawXauChart(value?.closes || []);
    renderM1Scan("xau", value?.m1_scan);
    if (activeOfficeRole === "xau" ||
            (officePairRoles.has(activeOfficeRole) && byId("office-question-symbol").value === "XAU/USD")) {
        refreshOpenOfficeReport();
    }
}

async function refreshSources() {
    try { renderSources(await api("/api/sources")); }
    catch (error) { renderSources(null, error.message); }
}

async function refreshXauAnalysis() {
    try { renderXauAnalysis(await api("/api/xau-analysis")); }
    catch (error) { renderXauAnalysis(null, error.message); }
}

async function refresh() {
    if (refreshing) return;
    refreshing = true;
    byId("refresh").disabled = true;
    const version = publishVersion;
    try {
        const value = await api("/api/snapshot");
        if (version === publishVersion) renderSnapshot(value);
    } catch (error) {
        if (version === publishVersion) renderSnapshot(null, error.message);
    } finally {
        refreshing = false;
        byId("refresh").disabled = false;
    }
}

function officeChatKey(role = activeOfficeRole, symbol = byId("office-question-symbol").value) {
    return officePairRoles.has(role) ? role + ":" + symbol : role;
}

function appendChat(text, kind, key = officeChatKey()) {
    const history = officeChats[key] || (officeChats[key] = []);
    history.push({text, kind});
    while (history.length > 20) history.shift();
    if (key === officeChatKey()) renderOfficeChat();
}

function renderOfficeChat() {
    const chat = byId("office-chat");
    chat.replaceChildren();
    const history = officeChats[officeChatKey()] || [];
    if (!history.length) {
        const empty = document.createElement("p");
        empty.className = "chat-empty";
        empty.textContent = "Tanya tentang data, konteks, atau alasan status saat ini.";
        chat.append(empty);
        return;
    }
    for (const entry of history.slice(-2)) {
        const line = document.createElement("p");
        line.className = "chat-" + entry.kind;
        line.textContent = entry.text;
        chat.append(line);
    }
    // Keep the start of the newest answer visible, even when it spans the feed.
    const latest = chat.lastElementChild;
    if (latest) chat.scrollTop = latest.getBoundingClientRect().top - chat.getBoundingClientRect().top + chat.scrollTop - chat.clientTop;
}

function reportValue(id, fallback = "Belum tersedia") {
    const value = byId(id)?.textContent?.trim();
    if (value && !["—", "–", "-"].includes(value)) return value;
    if (id.startsWith("scalp-")) {
        const state = byId("scalp-state")?.textContent?.trim();
        if (state === "Tidak tersedia") return "Data scalping tidak tersedia · feed atau endpoint belum terbaca";
        if (state === "Menunggu data") return "Data candle belum cukup atau belum segar";
    }
    return fallback;
}

function addReportItem(grid, label, value) {
    const item = document.createElement("div");
    item.className = "report-item";
    const term = document.createElement("dt");
    term.textContent = label;
    const detail = document.createElement("dd");
    detail.textContent = value || "Belum tersedia";
    const tone = reportTone(label, value);
    if (tone) {
        item.classList.add("report-item--" + tone);
        detail.classList.add("report-value--" + tone);
    }
    item.append(term, detail);
    grid.append(item);
}

function reportTone(label, value) {
    const text = String(value || "").trim();
    const combined = label + " " + text;
    if (!text || text === "—") return "";
    if (/(?:^|\s)-\s*[\d.,]+\s*(?:USD|net)|\b(ERROR|FAIL|STALE|GAGAL|KEDALUWARSA|NO_TRADE)\b|tidak tersedia/i.test(text)) return "risk";
    if (/\b(SKIP|WAIT|MENUNGGU|NETRAL|TRANSITION|OFF|BELUM|TIDAK KONSISTEN|TIDAK LOLOS)\b|belum (?:ada|cukup|terkonfirmasi|tersedia)/i.test(text)) return "caution";
    if (/\b(CANDIDATE|KANDIDAT|TERVALIDASI|TERKONFIRMASI|LULUS|SEARAH|CONTINUATION|BULLISH|LONG|UP|NAIK)\b/i.test(combined)) return "good";
    if (/\b(BEARISH|SHORT|DOWN|TURUN)\b/i.test(combined)) return "direction-down";
    if (/\b(REVERSAL|TRANSISI|NETRAL|NEUTRAL)\b/i.test(combined)) return "info";
    return "";
}

function refreshOpenOfficeReport() {
    if (activeOfficeRole === "entry" && document.activeElement?.closest(".sniper-filters")) return;
    if (!byId("office-report").open) return;
    const body = byId("office-report-body");
    const scroll = byId("office-report-scroll");
    const top = scroll.scrollTop;
    const entryView = document.activeElement?.dataset.entryView;
    renderOfficeReport(activeOfficeRole);
    scroll.scrollTop = top;
    if (entryView) {
        body.querySelector(`[data-entry-view="${entryView}"]`)?.focus({preventScroll: true});
    }
}

function appendProactiveReview(body, symbols) {
    const section = document.createElement("section");
    section.className = "report-section";
    const title = document.createElement("h3");
    title.textContent = "Penilaian otomatis Qwen";
    const note = document.createElement("p");
    note.className = "report-section-note";
    note.textContent = "Review riset dari candle tertutup. Status pemeriksaan entry tampil terpisah.";
    const grid = document.createElement("dl");
    grid.className = "report-grid";
    const statuses = {DATA_UNAVAILABLE: "Feed belum tersedia", MODEL_UNAVAILABLE: "Qwen belum memberi penilaian valid",
        STALE: "Penilaian kedaluwarsa"};
    const verdicts = {ENTRY_CANDIDATE: "Kandidat riset", WAIT: "Menunggu", SKIP: "SKIP"};
    for (const symbol of symbols) {
        const row = proactiveReviews?.pairs?.[symbol];
        const fresh = row?.status === "READY" && Date.parse(row.expires_utc) > Date.now();
        const status = fresh ? verdicts[row.verdict] : (row?.status === "READY" ? statuses.STALE :
            (statuses[row?.status] || (proactiveReviews ? "Menunggu penilaian pertama" : "Memuat penilaian")));
        addReportItem(grid, symbol, status);
        if (fresh && row.evidence?.length) {
            addReportItem(grid, "Dasar " + symbol + " · " + timeLabel(row.asof_utc, true) + " WITA",
                row.evidence.join(" · "));
        }
    }
    section.append(title, note, grid);
    body.append(section);
}

let readingProactiveReviews = false;
async function refreshProactiveReviews() {
    if (readingProactiveReviews || document.hidden) return;
    readingProactiveReviews = true;
    try {
        const result = await api("/api/qwen-review");
        if (JSON.stringify(result) === JSON.stringify(proactiveReviews)) return;
        proactiveReviews = result;
    } catch {
        proactiveReviews = {pairs: {"BTC/USD": {status: "MODEL_UNAVAILABLE"}, "XAU/USD": {status: "MODEL_UNAVAILABLE"}}};
    } finally {
        readingProactiveReviews = false;
    }
    if (activeOfficeRole === "entry" || activeOfficeRole === "qwen") refreshOpenOfficeReport();
}

let originalSetups = [];
let sniperWorkspace = null;
let activeEntryView = "scalper";
let sniperOrderFilter = "all";
let sniperOrderScope = "selected";
let sniperOrderEA = null;
const hiddenSniperTickets = new Map();

const sniperExpanded = {details: true, reactionDetails: true, orders: false};
const expandedOrderEvidence = new Set();

function sniperDisclosure(key, label, count) {
    const section = document.createElement("details");
    section.className = "sniper-disclosure";
    section.open = sniperExpanded[key];
    const title = document.createElement("summary");
    title.textContent = label;
    if (count !== undefined) {
        const badge = document.createElement("span");
        badge.className = "sniper-order-count";
        badge.textContent = String(count);
        title.append(badge);
    }
    section.append(title);
    section.addEventListener("toggle", () => {
        if (section.isConnected) sniperExpanded[key] = section.open;
    });
    return section;
}

function sniperDecisionCard(heading, rows, status, tone) {
    const section = document.createElement("section");
    section.className = "sniper-decision-card";
    const header = document.createElement("header");
    const title = document.createElement("h3");
    title.textContent = heading;
    header.append(title);
    if (status) {
        const badge = document.createElement("span");
        badge.className = "sniper-decision-status";
        badge.dataset.tone = tone;
        badge.textContent = status;
        header.append(badge);
    }
    const grid = document.createElement("dl");
    grid.className = "report-grid";
    for (const [label, value] of rows) {
        if (value) addReportItem(grid, label, value);
    }
    section.append(header, grid);
    return section;
}

function renderSniperAccount(body, account) {
    const info = document.createElement("dl");
    info.className = "report-grid sniper-account-grid";
    const accountRows = [
        ["Saldo akun", account?.balance],
        ["Ekuitas akun", account?.equity],
        ["P/L mengambang akun", account?.pnl],
    ];
    for (const [label, value] of accountRows) {
        const isPnl = label === "P/L mengambang akun";
        addReportItem(info, label, account?.available
            ? (isPnl && value > 0 ? "+" : "") + priceFormat.format(value) + " " + account.currency
            : "Menunggu data akun MT5");
        if (isPnl && account?.available && value !== 0) {
            applyPnlColor(info.lastElementChild, value);
        }
    }
    body.append(info);
}

function renderDailyActivity(body, symbol, ea, counts) {
    const rows = counts.map(([label, count]) =>
        [label, Number.isInteger(count) && count >= 0 ? String(count) : "Belum tersedia"]);
    const card = sniperDecisionCard("Aktivitas hari ini · " + symbol, rows, ea, "wait");
    const period = document.createElement("p");
    period.className = "candidate-period";
    period.textContent = "Hari broker · kandidat sejak EA dimuat";
    card.append(period);
    body.append(card);
}

function renderSniperWorkspace(body, symbol) {
    const live = symbol === "XAU/USD" ? sniperWorkspace?.xau : sniperWorkspace;
    const account = live?.available ? live : [sniperWorkspace, sniperWorkspace?.xau].find(row => row?.available);
    renderSniperAccount(body, account);
    renderDailyActivity(body, symbol, "Sniper Scalper", [
        ["Entry terisi", live?.entry_count],
        ["Kandidat setup", live?.count],
    ]);

    const details = sniperDisclosure("details", "Detail EA · " + symbol);
    const detailsGrid = document.createElement("dl");
    detailsGrid.className = "report-grid";
    if (!live?.available) {
        addReportItem(detailsGrid, "Status EA", "Menunggu snapshot EA Sniper " + symbol);
    } else {
        const decision = live.decision || {};
        const tone = live.status.startsWith("Kandidat") ? "pass" :
            live.status.startsWith("Tahan") ? "hold" : "wait";
        details.append(sniperDecisionCard("Setup saat ini", [
            ["Status", live.status], ["Setup", live.setup], ["Zona M5", decision.zone],
            ["Bukti M1", decision.trigger],
            ["Alasan filter", decision.filter],
        ], {pass: "Lolos filter", hold: "Ditahan", wait: "Menunggu"}[tone], tone));
        const trends = (live.trends || "").split("/").map(frame => frame.trim()).flatMap(frame => {
            const match = /^(M5|M15|M30|H1)\s+(.+)$/.exec(frame);
            return match ? [[match[1], match[2]]] : [];
        });
        if (trends.length) details.append(sniperDecisionCard("Konteks timeframe", trends));
        if (decision.flip_watch || decision.base_watch || decision.break_watch || decision.continuation_watch) {
            details.append(sniperDecisionCard("Pantauan riset M5", [
                ["S/R flip", decision.flip_watch], ["Supply & Demand", decision.base_watch],
                ["Break–base–retest", decision.break_watch], ["Swing dan batas base", decision.break_zone],
                ["Continuation M5 → M1", decision.continuation_watch], ["Level continuation", decision.continuation_levels],
            ]));
        }
        if (decision.order_status || decision.last_check) {
            details.append(sniperDecisionCard("Pemeriksaan order terakhir", [
                ["Hasil", decision.order_status], ["Bukti saat diperiksa", decision.last_check],
                ["Waktu (UTC)", decision.checked_at_utc], ["Rencana", decision.plan],
            ]));
        }
    }
    if (detailsGrid.childElementCount) details.append(detailsGrid);
    body.append(details);
    appendFirstTouchPreview(body, live?.decision);
    renderSniperOrders(body, symbol, account);
}

function appendFirstTouchPreview(body, source) {
    if (source?.first_reason === undefined) return;
    body.append(sniperDecisionCard("Limit saat sentuhan zona · Pratinjau", [
        ["Bid / Ask", source.quote_view || "Menunggu quote"],
        ["Sentuhan M1", source.touch_view],
        ["Status rencana", source.first_reason || "Menunggu zona aktif"],
        ["Entry, SL, TP", source.first_limit],
    ]));
}

function applyPnlColor(item, value) {
    if (!Number.isFinite(value) || value === 0) return;
    const tone = value > 0 ? "good" : "risk";
    item.classList.add("report-item--" + tone);
    item.querySelector("dd").classList.add("report-value--" + tone);
}

function filterSelect(label, options, value) {
    const select = document.createElement("select");
    select.setAttribute("aria-label", label);
    for (const [key, text] of options) select.append(new Option(text, key));
    select.value = value;
    return select;
}

const entryEAs = [["scalper", "Sniper Scalper"], ["reaction", "Zone Reaction"]];
const journalEAs = [["all", "Semua EA"], ...entryEAs, ["unknown", "EA belum tercatat"]];
const journalOutcomes = [["all", "Semua hasil"], ["DEAL_REASON_TP", "Kena TP"],
    ["DEAL_REASON_SL", "Kena SL"], ["DEAL_REASON_SO", "Stop Out"]];

function renderOrderCard(parent, row) {
    const article = document.createElement("article");
    article.className = "journal-order";
    const header = document.createElement("header");
    const name = document.createElement("strong");
    const side = row.side.replace(/^(POSITION|ORDER)_TYPE_/, "").replaceAll("_", " ");
    name.textContent = row.pair + " · " + side;
    const state = document.createElement("span");
    state.className = "journal-order-state";
    state.dataset.result = row.outcome || row.kind;
    state.textContent = row.status_label || (row.kind === "position" ? "Terbuka" : row.kind === "pending" ? "Pending" : "Ditutup");
    header.append(name, state);
    const identity = document.createElement("p");
    identity.className = "journal-order-identity";
    identity.textContent = (row.ea_label || "EA belum tercatat") + " · " +
        (row.kind === "closed" ? "Deal #" : "Tiket #") + row.ticket +
        (row.position && row.position !== "0" ? " · Posisi #" + row.position : "");
    const fields = document.createElement("dl");
    fields.className = "report-grid";
    const exactPrice = value => value && Number(value) !== 0 ? value : "Belum tercatat";
    const cash = value => Number.isFinite(value) ? priceFormat.format(value) + " " + (row.currency || "") : "Belum tercatat";
    for (const [label, value] of [
        ["Lot", row.lots || "Belum tercatat"], ["Entry", exactPrice(row.price)],
        [row.kind === "closed" ? "SL awal" : "SL", exactPrice(row.sl)],
        [row.kind === "closed" ? "TP awal" : "TP", exactPrice(row.tp)],
        ["Risiko ke SL (est.)", cash(row.entry_risk)],
        ["Risiko rencana EA", Number.isFinite(row.risk_pct) ? priceFormat.format(row.risk_pct) + "% ekuitas" : "Belum tercatat"],
    ]) addReportItem(fields, label, value);
    if (row.kind === "closed") addReportItem(fields, "Harga exit", exactPrice(row.exit_price));
    if (row.kind !== "pending") {
        const pnl = row.profit === "" ? NaN : Number(row.profit);
        addReportItem(fields, row.kind === "closed" ? "P/L deal keluar" : "P/L berjalan", cash(pnl));
        applyPnlColor(fields.lastElementChild, pnl);
    }
    const evidence = document.createElement("details");
    evidence.className = "journal-order-evidence";
    const evidenceKey = [row.pair, row.kind, row.ticket].join(":");
    evidence.open = expandedOrderEvidence.has(evidenceKey);
    evidence.addEventListener("toggle", () => {
        if (!evidence.isConnected) return;
        if (evidence.open) expandedOrderEvidence.add(evidenceKey);
        else expandedOrderEvidence.delete(evidenceKey);
    });
    const label = document.createElement("summary");
    label.textContent = "Bukti dan waktu order";
    const evidenceGrid = document.createElement("dl");
    evidenceGrid.className = "report-grid";
    addReportItem(evidenceGrid, "Alasan entry", row.evidence || "Belum tercatat");
    addReportItem(evidenceGrid, "Waktu broker", [row.opened && "Buka " + row.opened,
        row.closed && "Tutup " + row.closed].filter(Boolean).join(" · ") || "Belum tercatat");
    evidence.append(label, evidenceGrid);
    article.append(header, identity, fields, evidence);
    parent.append(article);
}

function renderSniperOrders(body, symbol, account) {
    const book = sniperWorkspace?.order_book;
    const orders = book?.rows || account?.orders || [];
    const pairCode = symbol.replace("/", "");
    const section = sniperDisclosure("orders", "Posisi, Pending & Riwayat", 0);
    const filters = document.createElement("div");
    filters.className = "sniper-filters";
    const pair = filterSelect("Cakupan pair", [["selected", symbol], ["all", "Semua pair"]], sniperOrderScope);
    const ea = filterSelect("Filter EA", journalEAs, sniperOrderEA ?? activeEntryView);
    const filter = filterSelect("Jenis order", [["all", "Semua order"], ["position", "Posisi terbuka"],
        ["pending", "Pending order"], ["closed", "Riwayat penutupan"], ...journalOutcomes.slice(1)], sniperOrderFilter);
    const clear = document.createElement("button");
    clear.type = "button";
    clear.textContent = "Clear All";
    clear.title = "Sembunyikan daftar " + symbol;
    const restore = document.createElement("button");
    restore.type = "button";
    restore.textContent = "Tampilkan kembali";
    const history = document.createElement("p");
    history.className = "sniper-history-note";
    const rows = document.createElement("div");
    rows.className = "journal-order-list";
    const key = row => row.kind + ":" + row.ticket;
    function renderRows() {
        rows.replaceChildren();
        const allPairs = pair.value === "all";
        const selected = orders.filter(row => row.pair === pairCode);
        const hidden = hiddenSniperTickets.get(pairCode);
        clear.disabled = allPairs || !selected.some(row => !hidden?.has(key(row)));
        restore.hidden = allPairs || !selected.some(row => hidden?.has(key(row)));
        const visible = orders.filter(row => (allPairs || row.pair === pairCode) &&
            (filter.value === "all" || filter.value === row.kind || filter.value === row.outcome) &&
            (ea.value === "all" || ea.value === (row.ea || "unknown")) &&
            !hiddenSniperTickets.get(row.pair)?.has(key(row)));
        const availablePairs = (book?.history_pairs || []).filter(code => allPairs || code === pairCode);
        history.textContent = availablePairs.length
            ? "Riwayat tersedia untuk " + availablePairs.join(", ") + " · 30 hari terakhir · maks. 100 deal penutupan per pair"
            : "Menunggu riwayat penutupan dari MT5.";
        section.querySelector(".sniper-order-count").textContent = String(visible.length);
        for (const row of visible) renderOrderCard(rows, row);
        if (!visible.length) {
            const empty = document.createElement("p");
            empty.textContent = !book?.available && !account?.available ? "Menunggu snapshot order MT5."
                : !restore.hidden ? "Tiket pair ini disembunyikan." : "Tidak ada order pada filter ini.";
            rows.append(empty);
        }
    }
    pair.addEventListener("change", () => { sniperOrderScope = pair.value; renderRows(); });
    ea.addEventListener("change", () => { sniperOrderEA = ea.value; renderRows(); });
    filter.addEventListener("change", () => { sniperOrderFilter = filter.value; renderRows(); });
    clear.addEventListener("click", () => {
        hiddenSniperTickets.set(pairCode, new Set(orders.filter(row => row.pair === pairCode).map(key)));
        renderRows();
        restore.focus();
    });
    restore.addEventListener("click", () => {
        hiddenSniperTickets.delete(pairCode);
        renderRows();
        clear.focus();
    });
    filters.append(pair, ea, filter, clear, restore);
    section.append(filters, history, rows);
    body.append(section);
    renderRows();
}

const journalDayFormat = new Intl.DateTimeFormat("id-ID", {dateStyle: "long", timeZone: "UTC"});
const expandedJournalDays = new Set();

function journalDeviceDay(utc) {
    if (!utc) return "";
    const date = new Date(utc);
    return [date.getFullYear(), date.getMonth() + 1, date.getDate()]
        .map((part, index) => String(part).padStart(index === 0 ? 4 : 2, "0")).join("-");
}

function formatJournalDay(day) {
    return journalDayFormat.format(new Date(day + "T00:00:00Z"));
}

function journalTotals(trades) {
    const reported = trades.filter(row => row.profit.trim() !== "" && Number.isFinite(Number(row.profit)));
    const wins = reported.filter(row => Number(row.profit) > 0).length;
    const losses = reported.filter(row => Number(row.profit) < 0).length;
    const pnl = reported.reduce((sum, row) => sum + Number(row.profit), 0);
    const cash = reported.length
        ? (pnl > 0 ? "+" : "") + priceFormat.format(pnl) + " " + reported[0].currency
        : "Belum tersedia";
    return {wins, losses, pnl, cash};
}

function renderJournalDays(parent, trades, localMode) {
    const days = new Map();
    for (const row of trades) {
        const day = row.journal_day;
        if (!days.has(day)) days.set(day, []);
        days.get(day).push(row);
    }
    for (const day of [...days.keys()].sort().reverse()) {
        const deals = days.get(day);
        const {wins, losses, pnl, cash} = journalTotals(deals);
        const section = document.createElement("details");
        section.className = "journal-day";
        section.open = expandedJournalDays.has(day);
        section.addEventListener("toggle", () => {
            if (!section.isConnected) return;
            if (section.open) expandedJournalDays.add(day);
            else expandedJournalDays.delete(day);
        });
        const heading = document.createElement("summary");
        const date = document.createElement("strong");
        date.textContent = day ? formatJournalDay(day) : "Tanggal belum tersedia";
        const count = document.createElement("span");
        count.className = "journal-day-count";
        count.textContent = deals.length + " deal · " + wins + " profit · " + losses + " rugi";
        const meta = document.createElement("span");
        meta.className = "journal-day-meta";
        meta.append(count);
        if (localMode) {
            const serverDays = [...new Set(deals.map(row => row.closed_date).filter(Boolean))].sort();
            if (serverDays.length) {
                const server = document.createElement("span");
                server.className = "journal-server-day";
                server.textContent = "Server MT5 · " + serverDays.map(formatJournalDay).join(" / ");
                meta.append(server);
            }
        }
        const profit = document.createElement("span");
        profit.className = "journal-day-profit";
        profit.textContent = cash;
        if (pnl !== 0) profit.classList.add(pnl > 0 ? "report-value--good" : "report-value--risk");
        const rows = document.createElement("div");
        rows.className = "journal-order-list";
        for (const row of deals) renderOrderCard(rows, row);
        heading.append(date, meta, profit);
        section.append(heading, rows);
        parent.append(section);
    }
}

function renderAutomaticJournal() {
    const dialog = byId("automatic-journal");
    if (!dialog.open) return;
    const pairFilter = byId("journal-pair");
    const eaFilter = byId("journal-ea");
    const outcomeFilter = byId("journal-outcome");
    const pair = pairFilter.value;
    const ea = eaFilter.value;
    const outcome = outcomeFilter.value;
    const from = byId("journal-from");
    const to = byId("journal-to");
    const start = from.value;
    const end = to.value;
    const invalidRange = !from.validity.valid || !to.validity.valid || Boolean(start && end && start > end);
    let period = "Semua tanggal";
    if (invalidRange) period = "Periksa tanggal";
    else if (start && start === end) period = formatJournalDay(start);
    else if (start && end) period = formatJournalDay(start) + " – " + formatJournalDay(end);
    else if (start) period = "Mulai " + formatJournalDay(start);
    else if (end) period = "Sampai " + formatJournalDay(end);
    const filterSummary = [pairFilter.selectedOptions[0].text, eaFilter.selectedOptions[0].text, period];
    if (outcome !== "all") filterSummary.push(outcomeFilter.selectedOptions[0].text);
    set("journal-filter-summary", filterSummary.join(" · "));
    const error = byId("journal-date-error");
    error.hidden = !invalidRange;
    error.textContent = invalidRange ? "Isi tanggal yang valid. Tanggal awal harus sama dengan atau sebelum tanggal akhir." : "";
    const download = byId("journal-export");
    const book = sniperWorkspace?.order_book;
    const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const localMode = Boolean(book?.broker_timezone && deviceZone);
    byId("journal-date-note").textContent = localMode
        ? "Waktu perangkat · " + deviceZone + ". Isi tanggal yang sama untuk melihat satu hari."
        : "Tanggal berdasarkan waktu server MT5. Isi tanggal yang sama untuk melihat satu hari.";
    const query = new URLSearchParams({pair, ea, outcome});
    if (start) query.set("from", start);
    if (end) query.set("to", end);
    if (localMode) query.set("tz", deviceZone);
    if (invalidRange) download.removeAttribute("href");
    else download.href = "/api/sniper-journal.xlsx?" + query;
    download.setAttribute("aria-disabled", String(invalidRange));

    const trades = invalidRange ? [] : (book?.rows || []).filter(row => row.kind === "closed" &&
        (pair === "all" || pair === row.pair) && (ea === "all" || ea === row.ea) &&
        (outcome === "all" || outcome === row.outcome))
        .map(row => ({...row, journal_day: localMode ? journalDeviceDay(row.closed_utc) : row.closed_date || ""}))
        .filter(row => (!start || (row.journal_day && row.journal_day >= start)) &&
            (!end || (row.journal_day && row.journal_day <= end)));
    const {wins, losses, pnl, cash} = journalTotals(trades);
    const summary = byId("journal-summary");
    summary.hidden = invalidRange;
    summary.replaceChildren();
    addReportItem(summary, "Deal penutupan", String(trades.length));
    addReportItem(summary, "Profit / Rugi", wins + " / " + losses);
    addReportItem(summary, "P/L deal keluar", cash);
    applyPnlColor(summary.lastElementChild, pnl);
    const rows = byId("journal-rows");
    rows.replaceChildren();
    renderJournalDays(rows, trades, localMode);
    byId("journal-daily").hidden = trades.length === 0;
    const pairs = (book?.history_pairs || []).filter(code => pair === "all" || code === pair);
    byId("journal-coverage").textContent = pairs.length
        ? "Snapshot " + pairs.join(", ") + " · 30 hari terakhir, maks. 100 deal penutupan per pair."
        : "Menunggu snapshot riwayat MT5 untuk pair ini.";
    byId("journal-empty").hidden = invalidRange || trades.length > 0;
}

function openAutomaticJournal({pair = "all", ea = "all"} = {}) {
    const dialog = byId("automatic-journal");
    byId("journal-pair").value = pair;
    byId("journal-ea").value = ea;
    byId("journal-outcome").value = "all";
    byId("journal-filters").open = false;
    dialog.showModal();
    dialog.querySelector(".journal-scroll").scrollTop = 0;
    renderAutomaticJournal();
    void refreshSniperWorkspace();
}

function renderZoneReactionWorkspace(body, symbol) {
    const snapshot = sniperWorkspace?.zone_reaction?.[symbol.replace("/", "")];
    const scalper = symbol === "XAU/USD" ? sniperWorkspace?.xau : sniperWorkspace;
    const account = snapshot?.account?.available ? snapshot.account : scalper;
    renderSniperAccount(body, account);
    renderDailyActivity(body, symbol, "Zone Reaction", [
        ["Entry terisi", snapshot?.account?.entry_count],
        ["Kandidat Sweep & Reclaim", snapshot?.candidate_count],
        ["Kandidat Reversal Neckline · riset", snapshot?.neckline_candidate_count],
    ]);
    const details = sniperDisclosure("reactionDetails", "Detail EA · " + symbol);
    body.append(details);
    if (!snapshot?.available) {
        details.append(sniperDecisionCard("Zone Reaction · " + symbol, [
            ["Status feed", "Menunggu snapshot segar dari EA Zone Reaction untuk " + symbol],
        ], "Menunggu data", "wait"));
        renderSniperOrders(body, symbol, account);
        return;
    }
    const candidate = snapshot.state === "candidate";
    details.append(sniperDecisionCard("Zone Reaction · " + symbol, [
        ["Status", snapshot.status],
        ["Arah", snapshot.side || "Belum ada zona"],
        ["Zona M15", snapshot.band || "Belum tersedia"],
        ["Batas batal", snapshot.invalidation || "Menunggu zona M15"],
        ["Candle M1 tertutup · waktu broker", snapshot.checked_at || "Belum tersedia"],
    ], candidate ? "Kandidat riset" : "Menunggu", candidate ? "pass" : "wait"));
    if (snapshot.limit_status !== undefined) {
        details.append(sniperDecisionCard("Rencana pending", [
            ["Mode", "Pratinjau harga · sweep dan reclaim M1"],
            [snapshot.limit_type || "Retest (Limit)", snapshot.limit_levels],
            ["Status Limit", snapshot.limit_status || "Menunggu konfirmasi M1"],
            [snapshot.stop_type || "Break lanjutan (Stop)", snapshot.stop_levels],
            ["Status Stop", snapshot.stop_status || "Menunggu konfirmasi M1"],
        ]));
    }
    if (snapshot.reversal_status !== undefined) {
        details.append(sniperDecisionCard("Reversal Neckline · Riset", [
            ["Status", snapshot.reversal_status], ["Alasan", snapshot.reversal_reason],
            ["Neckline dan base M15", snapshot.reversal_levels],
        ]));
    }
    appendFirstTouchPreview(details, snapshot);
    const decision = snapshot.account?.decision;
    if (decision?.order_status || decision?.last_check) {
        details.append(sniperDecisionCard("Pemeriksaan order terakhir", [
            ["Hasil", decision?.order_status], ["Bukti saat diperiksa", decision?.last_check],
            ["Waktu (UTC)", decision?.checked_at_utc], ["Rencana", decision?.plan],
        ]));
    }
    details.append(sniperDecisionCard("Kandidat terakhir", snapshot.last_time ? [
        ["Arah", snapshot.last_side], ["Waktu broker", snapshot.last_time], ["Zona M15", snapshot.last_band],
        ["Close pemicu M1", snapshot.last_close], ["Batas risiko struktur", snapshot.last_reference],
    ] : [["Status", "Belum ada kandidat pada sesi EA ini"]]));
    renderSniperOrders(body, symbol, account);
}

const autoEntryLabels = new Map([
    ["AUTO DEMO", "Auto Entry ON · DEMO"],
    ["AUTO OFF", "Auto Entry OFF"],
    ["ALGO OFF", "Auto OFF · Algo Trading"],
    ["KILL SWITCH", "Auto OFF · Kill switch"],
    ["BUKAN DEMO", "Auto OFF · Akun bukan DEMO"],
    ["AKUN DI LUAR PROFIL", "Auto OFF · Akun di luar profil"],
    ["MT5 TERPUTUS", "Auto OFF · MT5 terputus"],
]);

function updateEntryAutoIndicator(indicator, ea, symbol) {
    const account = ea === "reaction"
        ? sniperWorkspace?.zone_reaction?.[symbol.replace("/", "")]?.account
        : symbol === "XAU/USD" ? sniperWorkspace?.xau : sniperWorkspace;
    const mode = account?.available ? account.decision?.auto_mode : null;
    indicator.dataset.mode = mode === "AUTO DEMO" ? "on" : autoEntryLabels.has(mode) ? "off" : "unknown";
    const legacySnapshot = account?.available && mode === undefined;
    indicator.textContent = autoEntryLabels.get(mode) ?? (legacySnapshot
        ? "Perlu muat ulang EA"
        : account?.available ? "Status auto tidak dikenali" : "Menunggu snapshot EA");
    indicator.title = legacySnapshot
        ? "Snapshot masih memakai format lama. Muat versi EA terbaru pada chart MT5 untuk membaca status Auto Entry."
        : "";
}

function renderEntryWorkspace(body, symbol) {
    const tabs = document.createElement("div");
    tabs.className = "entry-report-tabs";
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "Tampilan pemeriksaan setup");
    const content = document.createElement("div");
    content.className = "entry-workspace-content";
    const buttons = [];
    function renderView() {
        for (const button of buttons) {
            button.setAttribute("aria-pressed", String(button.dataset.entryView === activeEntryView));
        }
        content.replaceChildren();
        if (activeEntryView === "reaction") renderZoneReactionWorkspace(content, symbol);
        else renderSniperWorkspace(content, symbol);
    }
    for (const [key, label] of entryEAs) {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.entryView = key;
        const name = document.createElement("span");
        name.textContent = label;
        const indicator = document.createElement("span");
        indicator.className = "ea-auto-state";
        updateEntryAutoIndicator(indicator, key, symbol);
        button.append(name, indicator);
        button.addEventListener("click", () => {
            if (activeEntryView === key) return;
            activeEntryView = key;
            sniperOrderEA = null;
            renderView();
        });
        tabs.append(button);
        buttons.push(button);
    }
    const journal = document.createElement("button");
    journal.type = "button";
    journal.className = "journal-launch";
    journal.textContent = "Lihat jurnal otomatis";
    journal.setAttribute("aria-haspopup", "dialog");
    journal.addEventListener("click", () => openAutomaticJournal({
        pair: sniperOrderScope === "all" ? "all" : symbol.replace("/", ""),
        ea: sniperOrderEA ?? activeEntryView,
    }));
    const actions = document.createElement("div");
    actions.className = "entry-workspace-actions";
    actions.append(tabs, journal);
    body.append(actions, content);
    renderView();
}

let readingSniperWorkspace = false;
function renderBoardEntries() {
    for (const [key, pair, scalper] of [["btc", "BTCUSD", sniperWorkspace],
        ["xau", "XAUUSD", sniperWorkspace?.xau]]) {
        const reaction = sniperWorkspace?.zone_reaction?.[pair]?.account;
        const snapshot = [scalper, reaction].filter(row => row?.available && Number.isInteger(row.pair_entry_count))
            .sort((a, b) => b.written_at - a.written_at)[0];
        set("board-entry-" + key, "Entry: " + (snapshot?.pair_entry_count ?? "—"));
    }
}

async function refreshSniperWorkspace() {
    if (readingSniperWorkspace) return;
    readingSniperWorkspace = true;
    try {
        sniperWorkspace = await api("/api/sniper-workspace");
    } catch {
        sniperWorkspace = null;
    } finally {
        readingSniperWorkspace = false;
        renderBoardEntries();
        if (byId("automatic-journal")?.open) renderAutomaticJournal();
        else if (activeOfficeRole === "entry" && byId("office-report").open) {
            if (document.activeElement?.closest(".sniper-filters")) {
                const symbol = byId("office-question-symbol").value;
                byId("office-report-body").querySelectorAll("[data-entry-view]").forEach(button =>
                    updateEntryAutoIndicator(button.querySelector(".ea-auto-state"), button.dataset.entryView, symbol));
            } else {
                refreshOpenOfficeReport();
            }
        }
    }
}

function renderZoneReport(body, symbol, value, error) {
    const status = zoneReviewStatus(value, error);
    const review = value?.review;
    const zone = review?.entry_zone;
    const last = value?.closed_price;
    const currency = " " + symbol.split("/")[1];
    const validRange = Number.isFinite(zone?.lower) && Number.isFinite(zone?.upper);
    const relation = validRange && Number.isFinite(last)
        ? last < zone.lower ? price(zone.lower - last) + currency + " di bawah zona"
            : last > zone.upper ? price(last - zone.upper) + currency + " di atas zona" : "Di dalam zona"
        : "Belum bisa dibandingkan";
    const invalidation = review?.invalidation;
    const invalidationText = Number.isFinite(invalidation?.price)
        ? (invalidation.type === "close_below" ? "Close di bawah " :
            invalidation.type === "close_above" ? "Close di atas " : "") + price(invalidation.price)
        : "Belum ditetapkan";
    const direction = review?.direction === "UP" ? "Naik" : review?.direction === "DOWN" ? "Turun" : "Belum ditentukan";
    const confirmed = status.state === "candidate" && review?.setup && review?.trigger;
    body.append(sniperDecisionCard("Zona pantau · " + symbol, [
        ["Zona M5", validRange ? price(zone.lower) + " – " + price(zone.upper) + currency : "Belum ada zona terpilih"],
        ["Jenis dan arah", [zone?.type?.replaceAll("_", " "), direction].filter(Boolean).join(" · ")],
        ["Close terakhir", Number.isFinite(last) ? price(last) + currency : "Belum tersedia"],
        ["Posisi terhadap zona", relation],
        ["Level batal", invalidationText],
    ], status.label, status.tone));
    body.append(sniperDecisionCard("Konfirmasi dan alasan", [
        ["Alasan", value?.reason_labels?.join(" ") || (error ? "Feed terbaru belum bisa dibaca." : "Menunggu analisis.")],
        ["Setup M5", evidence(review?.setup, "Belum terkonfirmasi")],
        ["Pemicu M1", evidence(review?.trigger, "Belum terkonfirmasi")],
        ["Timeframe searah", review?.confluence ? framesLabel(review.confluence.aligned_timeframes) : "Belum dinilai"],
        ["Timeframe konflik", review?.confluence ? framesLabel(review.confluence.conflicting_timeframes) : "Belum dinilai"],
        ["R:R proyeksi sebelum biaya", confirmed && Number.isFinite(review.quality?.worst_edge_rr_before_costs)
            ? price(review.quality.worst_edge_rr_before_costs) : "Belum dinilai"],
        ["Berlaku hingga", review?.expires_utc ? timeLabel(review.expires_utc, true) + " WITA" : "Belum ditetapkan"],
        ["Sumber dan waktu", (symbol === "XAU/USD" ? "MT5 broker" : "Kraken spot") +
            (value?.asof_utc ? " · " + timeLabel(value.asof_utc, true) + " WITA" : "")],
    ]));
}

function renderOfficeReport(role) {
    const config = officeRoles[role] || officeRoles.data;
    const symbol = byId("office-question-symbol").value;
    const xau = symbol === "XAU/USD";
    const marketReport = role === "data" || role === "xau";
    byId("office-report-role").textContent = config.name.toLocaleUpperCase("id-ID");
    byId("office-report-title").textContent = role === "data" ? "Data " + symbol : config.title;
    byId("office-report-subtitle").textContent = "Laporan terkini · " + config.focus + ".";
    const body = byId("office-report-body");
    body.replaceChildren();
    if (role === "entry") {
        byId("office-report-title").textContent = "Pemeriksaan Setup";
        byId("office-report-subtitle").textContent = "Detail EA instrumen terpilih dan ringkasan akun MT5.";
        renderEntryWorkspace(body, symbol);
        return;
    }
    if (role === "zone") {
        renderZoneReport(body, symbol, xau ? xauSnapshot : snapshot,
            !byId(xau ? "xau-analysis-error" : "market-error").hidden);
        return;
    }
    const summary = document.createElement("p");
    summary.className = "report-summary";
    if (role === "xau") {
        summary.textContent = "Review XAU/USD · " + reportValue("xau-decision") + ". " + reportValue("xau-reason");
    } else if (role === "data") {
        summary.textContent = "Harga " + symbol + " terakhir " + reportValue(xau ? "xau-price" : "price") + "; status feed " + reportValue(xau ? "xau-analysis-status" : "feed-status") + ". Data waktu candle dan kutipan MT5 di bawah berasal dari panel riset yang terpisah.";
    } else if (role === "entry") {
        summary.textContent = "Review " + symbol + " saat ini " + reportValue(xau ? "xau-decision" : "decision") + ". Pemeriksa menunggu bukti setup dan pemicu yang sudah tertutup; keputusan ini tidak mengirim order.";
    } else {
        summary.textContent = "Qwen lokal membantu menjelaskan data dan bukti yang sudah tersedia. Status deterministik tetap menjadi sumber review, dan order otomatis OFF.";
    }
    body.append(summary);
    if (marketReport) {
        const chartSection = document.createElement("section");
        chartSection.className = "report-section report-market-section";
        const chartHeading = document.createElement("h3");
        chartHeading.textContent = "Grafik " + symbol + " · M1";
        const chartNote = document.createElement("p");
        chartNote.className = "report-section-note";
        chartNote.textContent = xau ? "Harga penutupan hingga 90 candle M1 dari broker MT5 · waktu WITA."
            : "90 candle tertutup dari feed Kraken spot. Ini chart riset, terpisah dari harga broker MT5.";
        const plot = document.createElement("div");
        plot.className = "plot report-market-plot";
        const canvas = document.createElement("canvas");
        canvas.setAttribute("role", "img");
        canvas.setAttribute("aria-label", "Grafik harga penutupan M1 " + symbol);
        const empty = document.createElement("p");
        empty.textContent = "Menunggu candle tertutup.";
        plot.append(canvas, empty);
        chartSection.append(chartHeading, chartNote, plot);
        body.append(chartSection);
        requestAnimationFrame(() => {
            if (!canvas.isConnected || !byId("office-report").open) return;
            if (xau) drawXauChart(xauSnapshot?.closes || [], canvas, empty);
            else drawChart(canvas, empty);
        });
    }
    const grid = document.createElement("dl");
    grid.className = "report-grid";
    const rows = marketReport ? (xau ? [
        ["Instrumen", symbol], ["Harga penutupan terakhir", reportValue("xau-price")],
        ["Status feed", reportValue("xau-analysis-status")], ["Kondisi H1", reportValue("xau-state")],
        ["Bias", reportValue("xau-bias")], ["Review setup", reportValue("xau-decision")],
        ["Setup M5", reportValue("xau-setup")], ["Pemicu M1", reportValue("xau-trigger")],
        ["Zona M5", reportValue("xau-zone")], ["Level batal", reportValue("xau-invalidation")],
        ["R:R proyeksi", reportValue("xau-rr")], ["Struktur mikro M1", reportValue("m1-xau-summary")],
        ["Waktu analisis", reportValue("xau-asof")],
    ] : [
        ["Instrumen", symbol],
        ["Harga penutupan", reportValue("price")], ["Perubahan pada jendela chart", reportValue("movement")],
        ["Status sumber", reportValue("feed-status")],
        ["Candle terakhir H1", byId("frames")?.querySelectorAll("dd")[0]?.textContent || "—"],
        ["Candle terakhir M15", byId("frames")?.querySelectorAll("dd")[1]?.textContent || "—"],
        ["Candle terakhir M5", byId("frames")?.querySelectorAll("dd")[2]?.textContent || "—"],
        ["Candle terakhir M1", byId("frames")?.querySelectorAll("dd")[3]?.textContent || "—"],
        ["BTCUSD Bid / Ask broker", reportValue("scalp-bid") + " / " + reportValue("scalp-ask")],
        ["Spread broker", reportValue("scalp-spread")], ["Kutipan MT5 diperbarui", reportValue("scalp-quote-time")],
    ]) : role === "entry" ? [
        ["Instrumen", symbol], ["Keputusan review", reportValue(xau ? "xau-decision" : "decision")],
        ["Alasan keputusan", reportValue(xau ? "xau-reason" : "reason")],
        ["Setup M5", reportValue(xau ? "xau-setup" : "setup")], ["Pemicu M1", reportValue(xau ? "xau-trigger" : "trigger")],
        ["Berlaku hingga", xau ? "Lihat batas validitas pada panel XAU/USD" : reportValue("expires", "Belum ditetapkan · belum ada setup valid")],
        ["Profil pantauan", byId("analysis-profile")?.selectedOptions?.[0]?.textContent || "—"],
        ["Order otomatis", "Status eksekusi tersedia di panel Pilot DEMO"],
    ] : [
        ["Model", reportValue("qwen-model")], ["Kesiapan lokal", reportValue("qwen-status")],
        ["Instrumen untuk pertanyaan", symbol],
        ["Sumber jawaban", "Qwen lokal menjelaskan snapshot analisis yang tersedia"],
        ["Batas tugas", "Tidak mengubah review deterministik dan tidak mengirim order"],
    ];
    rows.forEach(([label, value]) => addReportItem(grid, label, value));
    body.append(grid);
    if (role === "entry") {
        const brokerPlan = originalSetups.find(row => row.symbol === symbol.replace("/", ""));
        if (brokerPlan) body.append(renderOriginalSetup(brokerPlan));
    }
    if (role === "entry" || role === "qwen") {
        appendProactiveReview(body, role === "entry" ? [symbol] : ["BTC/USD", "XAU/USD"]);
    }

}

function openOfficeReport(role, pair = role === "xau" ? "XAU/USD" : "BTC/USD") {
    activeOfficeRole = role;
    const instrument = byId("office-question-symbol");
    instrument.value = pair;
    instrument.disabled = role === "xau";
    if (officePairRoles.has(role)) byId("office-report-pair").append(instrument);
    else byId("office-question").before(instrument);
    renderOfficeReport(role);
    renderOfficeChat();
    byId("office-discussion").open = role === "qwen";
    byId("office-report").showModal();
    byId("office-report-scroll").scrollTop = 0;
    if (role === "entry") void refreshSniperWorkspace();
    if (role === "xau") void refreshXauAnalysis();
    if (officePairRoles.has(role)) refreshOfficePair(role);
    if (role === "qwen" || role === "entry") void refreshProactiveReviews();
}

function refreshOfficePair(role) {
    const instrument = byId("office-question-symbol");
    if (instrument.value === "XAU/USD") {
        void refreshXauAnalysis();
    } else {
        void refreshScalpResearch().then(() => {
            if (byId("office-report").open && activeOfficeRole === role && instrument.value === "BTC/USD") {
                renderOfficeReport(role);
            }
        });
    }
}

function closeOfficeReport() {
    byId("office-report").close();
}

async function submit(question) {
    if (!question || asking) return;
    const symbol = byId("office-question-symbol").value;
    const deskRole = activeOfficeRole;
    const chatKey = officeChatKey(deskRole, symbol);
    const role = officeRoles[deskRole] || officeRoles.data;
    const contextualQuestion = ("Peran " + role.name + "; tugas " + role.focus + "; instrumen " + symbol + ". Jelaskan pertanyaan berikut berdasarkan data snapshot terbaru. Jangan mengubah review deterministik atau menyuruh mengirim order. ") + question.slice(0, 760);
    asking = true;
    byId("office-question").value = "";
    byId("office-send").disabled = true;
    document.querySelectorAll("[data-office-question]").forEach(button => button.disabled = true);
    appendChat(question, "user");
    renderRuntime();
    try {
        const result = await api("/api/ask", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({question: contextualQuestion, symbol}),
        });
        publishVersion++;
        if (result.snapshot?.symbol === "XAU/USD") renderXauAnalysis(result.snapshot);
        else renderSnapshot(result.snapshot);
        appendChat(result.answer, "answer", chatKey);
        if (activeOfficeRole === deskRole && byId("office-report").open) renderOfficeReport(deskRole);
    } catch (error) {
        if (error.decision === "SKIP") {
            publishVersion++;
            if (symbol === "XAU/USD") renderXauAnalysis(null, error.message);
            else renderSnapshot(null, error.message);
        }
        appendChat(error.message, "error", chatKey);
    } finally {
        asking = false;
        byId("office-send").disabled = false;
        document.querySelectorAll("[data-office-question]").forEach(button => button.disabled = false);
        void refreshRuntime();
    }
}

byId("refresh").addEventListener("click", () => {
    void refresh();
    void refreshXauAnalysis();
    void refreshRuntime();
    void refreshSniperWorkspace();
});
byId("analysis-profile").addEventListener("change", renderProfile);
renderProfile();
byId("office-chat-form").addEventListener("submit", event => {
    event.preventDefault();
    void submit(byId("office-question").value.trim());
});
document.querySelectorAll("[data-office-question]").forEach(button => {
    button.addEventListener("click", () => void submit(button.dataset.officeQuestion));
});
document.querySelectorAll(".desk[data-role]").forEach(desk => {
    desk.addEventListener("click", () => openOfficeReport(desk.dataset.role));
});
initMarketPager();
byId("dashboard-entry").addEventListener("click", () => openOfficeReport("entry"));
byId("dashboard-journal").addEventListener("click", () => openAutomaticJournal());
byId("office-report-close").addEventListener("click", closeOfficeReport);
byId("journal-close").addEventListener("click", () => byId("automatic-journal").close());
for (const id of ["journal-pair", "journal-ea", "journal-outcome", "journal-from", "journal-to"]) {
    byId(id).addEventListener("change", renderAutomaticJournal);
}
byId("journal-reset-dates").addEventListener("click", () => {
    byId("journal-from").value = "";
    byId("journal-to").value = "";
    renderAutomaticJournal();
});

byId("office-question-symbol").addEventListener("change", () => {
    if (activeOfficeRole === "entry") sniperOrderScope = "selected";
    renderOfficeReport(activeOfficeRole);
    if (officePairRoles.has(activeOfficeRole)) {
        byId("office-report-scroll").scrollTop = 0;
        byId("office-question").value = "";
        renderOfficeChat();
        refreshOfficePair(activeOfficeRole);
    }
});
byId("office-report").addEventListener("click", event => {
    if (event.target === byId("office-report")) closeOfficeReport();
});
new ResizeObserver(() => drawChart()).observe(byId("chart").parentElement);
void refresh();
void refreshRuntime();
void refreshSources();
void refreshXauAnalysis();
setInterval(() => { if (!document.hidden) void refresh(); }, 30_000);
setInterval(() => { if (!document.hidden) void refreshRuntime(); }, 6_000);
setInterval(() => { if (!document.hidden) void refreshSources(); }, 60_000);
setInterval(() => { if (!document.hidden) void refreshXauAnalysis(); }, 30_000);

const roleInfo = {
    data: ["Bianca · BTC/USD", "Memeriksa candle"],
    zone: ["Analis Zona", "Menghitung zona"],
    entry: ["Pemeriksa Entry", "Memeriksa setup"],
    qwen: ["Gwen", "Menyusun jawaban"],
    xau: ["Xavier · XAU/USD", "Memeriksa candle emas"],
};
const deskRestActivities = ["coffee", "water", "snack", "stretch", "read"];
const deskRestLabels = {
    coffee: "Minum kopi sebentar",
    water: "Minum air sebentar",
    snack: "Makan camilan sebentar",
    stretch: "Peregangan ringan",
    read: "Baca catatan",
};
const deskRestRoles = Object.keys(roleInfo);

function deskRestActivity(role) {
    const offset = Math.max(0, deskRestRoles.indexOf(role)) * 19;
    const phase = (Date.now() / 1000 + offset) % 160;
    const windows = [0, 32, 64, 96, 128];
    const index = windows.findIndex(start => phase >= start && phase < start + 6);
    return index < 0 ? "rest" : deskRestActivities[index];
}

const characterThoughts = {
    data: {rest: "Aku cek feed dan candle terbaru dulu…", work: "Lagi merapikan data pasar…"},
    zone: {rest: "Zona ini masih perlu kupastikan…", work: "Lagi memetakan area harga…"},
    entry: {rest: "Tunggu candle pemicu tutup dulu…", work: "Lagi memeriksa setup entry…"},
    qwen: {rest: "Aku rangkum buktinya dulu, ya…", work: "Lagi menyusun jawaban…"},
    xau: {rest: "Aku cek candle emas dulu…", work: "Lagi memeriksa feed emas…"},
    coffee: "Kopi dulu sebentar, ya…",
    water: "Minum air dulu biar fokus…",
    snack: "Ambil camilan dulu, sebentar…",
    stretch: "Peregangan dulu ah…",
    read: "Baca catatan sebentar…",
    error: "Hmm, ada data yang perlu dicek lagi…",
    offline: "Koneksi lokal belum terbaca…",
};

function setCharacterStatus(role, status, activity = null) {
    set("activity-" + role, status);
    let thought = activity ? characterThoughts[activity] : null;
    if (!thought && /Status tidak tersedia/.test(status)) thought = characterThoughts.offline;
    if (!thought && /perlu diperiksa/.test(status)) thought = characterThoughts.error;
    if (!thought) {
        const desk = document.querySelector('[data-role="' + role + '"]');
        const idle = desk?.dataset.idle;
        thought = characterThoughts[idle] ||
            (activeRoles.has(role) ? characterThoughts[role].work : characterThoughts[role].rest);
    }
    set("bubble-" + role, thought);
}

let pollingActivity = false;
let activeRoles = new Set();

async function refreshActivity() {
    if (pollingActivity || document.hidden) return;
    pollingActivity = true;
    try {
        const activity = await api("/api/activity");
        activeRoles = new Set(activity.active);
        for (const desk of document.querySelectorAll("[data-role]")) {
            const role = desk.dataset.role;
            const active = activity.active.includes(role);
            const last = activity.recent.find(event => event.role === role);
            desk.classList.toggle("working", active);
            if (active) {
                delete desk.dataset.idle;
                setCharacterStatus(role, roleInfo[role][1]);
                continue;
            }
            if (last?.outcome === "error") {
                desk.dataset.idle = "rest";
                setCharacterStatus(role, "Siaga · perlu diperiksa", "error");
            } else {
                const idle = deskRestActivity(role);
                desk.dataset.idle = idle;
                setCharacterStatus(role, deskRestLabels[idle] || "Siaga", idle);
            }
        }
    } catch {
        document.querySelectorAll("[data-role]").forEach(desk => {
            desk.classList.remove("working");
            delete desk.dataset.idle;
            setCharacterStatus(desk.dataset.role, "Status tidak tersedia", "offline");
        });
    } finally {
        pollingActivity = false;
    }
}
void refreshActivity();
setInterval(() => { void refreshActivity(); }, 800);
setInterval(() => { void refreshProactiveReviews(); }, 15_000);

const gateNames = {
    fixed_evaluation_window_elapsed: "Periode evaluasi tetap berakhir",
    complete_days: "30 hari UTC lengkap",
    closed_trades: "Minimal 100 posisi tertutup dalam periode",
    coverage: "Minimal 95% observasi tepat waktu",
    data_integrity: "Data tanpa revisi atau gap posisi",
    positive_net_and_profit_factor: "Hasil bersih positif dan profit factor ≥ 1,10",
    closed_drawdown: "Drawdown posisi tertutup ≤ 10R",
    both_halves_positive_after_stress: "Kedua paruh periode positif pada biaya 2×",
    stress_bootstrap_lower_bound_positive: "Batas bawah uji statistik biaya 2× positif",
};
let readingBrokerCohort = false;
async function refreshBrokerCohort() {
    if (readingBrokerCohort) return;
    readingBrokerCohort = true;
    try {
        const report = await api("/api/broker-cohort");
        const symbols = report.symbols || {};
        const countM1 = symbol => Number(symbols[symbol]?.candles?.M1?.count || 0);
        const rangeM1 = symbol => {
            const series = symbols[symbol]?.candles?.M1;
            if (!series) return "Belum ada candle";
            return timeLabel(series.first_open_utc) + " – " + timeLabel(series.latest_open_utc) + " WITA";
        };
        set("broker-cohort-window", "Arsip mulai " + timeLabel(report.frozen_at_utc) + " WITA · candle baru MT5");
        set("broker-btc-m1", countM1("BTCUSD") + " candle");
        set("broker-xau-m1", countM1("XAUUSD") + " candle");
        set("broker-btc-range", rangeM1("BTCUSD"));
        set("broker-xau-range", rangeM1("XAUUSD"));
        set("broker-gaps", Object.values(symbols).reduce((sum, item) => sum + Number(item.gaps || 0), 0));
        set("broker-revisions", Object.values(symbols).reduce((sum, item) => sum + Number(item.revisions || 0), 0));
        const running = Object.values(symbols).every(item => item.latest_cycle?.state === "OK");
        chip("broker-cohort-state", running ? "Feed berjalan" : "Perlu diperiksa", running ? "good" : "warn");
        set("broker-cohort-note", "Data prospektif mentah · gerbang strategi belum dimulai · demo/real order OFF");
    } catch (error) {
        chip("broker-cohort-state", "Status tidak tersedia", "warn");
        set("broker-cohort-note", "Arsip broker tidak tersedia: " + error.message + " · order OFF");
    } finally {
        readingBrokerCohort = false;
    }
}
void refreshBrokerCohort();
setInterval(() => { void refreshBrokerCohort(); }, 15_000);

let readingValidation = false;
async function refreshValidation() {
    if (readingValidation) return;
    readingValidation = true;
    const notice = byId("validation-error");
    try {
        const result = await api("/api/validation");
        const positions = result.positions;
        notice.hidden = true;
        set("validation-window", timeLabel(result.evaluation_start_utc) + " – " +
            timeLabel(result.evaluation_end_utc) + " WITA");
        chip("strategy-readiness", result.strategy_gate_passed ? "Strategi lulus" : "Strategi belum lulus",
            result.strategy_gate_passed ? "good" : "warn");
        set("sim-positions", positions.closed + " tertutup");
        set("sim-open", positions.open + " terbuka · " + positions.pending + " menunggu");
        set("sim-net", Number.isFinite(Number(positions.net_usdt)) ?
            price(Number(positions.net_usdt)) + " USDT" : "—");
        set("sim-cost", price(Number(positions.costs_usdt)) + " USDT biaya simulasi");
        set("sim-stress", price(positions.stress_r) + " R");
        set("validation-coverage", result.cohort_coverage === null ? "Belum mulai" :
            price(result.cohort_coverage * 100) + "%");
        set("validation-days", result.complete_days + " / " + result.targets.days + " hari");
        set("validation-observation", "Observasi terakhir · " +
            (result.latest_observation_utc ? timeLabel(result.latest_observation_utc) + " WITA" : "belum ada"));
        const gates = result.gates || {};
        set("gates-pending", Object.values(gates).filter(passed => !passed).length + " belum lolos");
        const items = Object.entries(gates).map(([key, passed]) => {
            const li = document.createElement("li");
            li.textContent = (passed ? "Lolos · " : "Belum · ") +
                (gateNames[key] || (key === "broker_validation" ? "Verifikasi broker demo" : key));
            li.className = passed ? "gate-passed" : "";
            return li;
        });
        byId("gates").replaceChildren(...items);
    } catch (error) {
        notice.textContent = "Status validasi tidak tersedia. " + error.message;
        notice.hidden = false;
        chip("strategy-readiness", "Status strategi tidak tersedia", "warn");
        for (const id of ["sim-positions", "sim-open", "sim-net", "sim-cost", "sim-stress",
            "validation-coverage", "validation-days", "gates-pending"]) set(id, "—");
        byId("gates").replaceChildren();
    } finally {
        readingValidation = false;
    }
}

const mt5QuoteClock = new Intl.DateTimeFormat("id-ID", {
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZone: "Asia/Makassar",
});
function renderScalpQuote(profile) {
    const bid = profile?.bid, ask = profile?.ask;
    const updated = new Date(profile?.collected_at_utc);
    const valid = Number.isFinite(bid) && bid > 0 && Number.isFinite(ask) &&
        ask >= bid && Number.isFinite(updated.valueOf()) && Number.isFinite(profile.age_seconds);
    set("scalp-bid", valid ? price(bid) : "—");
    set("scalp-ask", valid ? price(ask) : "—");
    set("scalp-spread", valid ? price(ask - bid) : "—");
    const freshness = valid && profile.age_seconds > 20 ? "Kutipan basi · " : "";
    set("scalp-quote-time", valid ? freshness + "Update MT5 " + mt5QuoteClock.format(updated) + " WITA"
        : "Kutipan BTCUSD dari MT5 belum tersedia.");
}

let readingBrokerProfile = false;
async function refreshBrokerProfile() {
    if (readingBrokerProfile) return;
    readingBrokerProfile = true;
    const target = byId("broker-profile-status");
    try {
        const report = await api("/api/broker-profile");
        const profiles = report.profiles || [];
        renderScalpQuote(profiles.find(profile => profile.symbol === "BTCUSD"));
        const details = profiles.map(profile => {
            if (!profile.account_currency) return profile.symbol + ": " +
                ((profile.reasons || ["Belum ada profil"]).join("; "));
            const spreadCost = Number(profile.min_lot_spread_cost).toLocaleString("id-ID", {maximumFractionDigits: 3});
            const riskPct = Number(profile.min_lot_spread_vs_risk_budget_pct).toLocaleString("id-ID", {maximumFractionDigits: 1});
            const accountPermission = profile.account_trade_allowed ? "akun manual aktif" : "izin akun OFF";
            const algoPermission = profile.terminal_trade_allowed ? "Algo Trading aktif" : "Algo Trading OFF (manual tetap bisa)";
            return profile.symbol + " · " + profile.state + " · equity " +
                Number(profile.equity).toLocaleString("id-ID", {maximumFractionDigits: 2}) + " " +
                profile.account_currency + " · " + accountPermission + " · " + algoPermission +
                " · spread lot min " + spreadCost + " " + profile.account_currency +
                " (" + riskPct + "% batas risiko)";
        });
        target.textContent = (details.length ? details.join(" | ") : "Profil belum tersedia.") +
            " · order OFF" + (report.final_broker_validation_passed ? "" : " · validasi broker belum lolos");
        target.title = (report.reasons || []).join("\n");
    } catch (error) {
        renderScalpQuote();
        target.textContent = "Status MT5 tidak tersedia: " + error.message + " · order OFF";
    } finally {
        readingBrokerProfile = false;
    }
}
void refreshBrokerProfile();
setInterval(() => { void refreshBrokerProfile(); }, 5_000);

let readingDemoPilotStatus = false;
async function refreshDemoPilotStatus() {
    if (readingDemoPilotStatus) return;
    readingDemoPilotStatus = true;
    try {
        const status = await api("/api/demo-pilot");
        const profile = status.profile || {};
        const ready = status.state === "READY_FOR_EXPLICIT_REVIEW";
        chip("demo-pilot-state", ready ? "Siap ditinjau" : "Order terkunci", ready ? "warn" : "fail");
        set("pilot-profile", [profile.account_mode, profile.server, profile.currency].filter(Boolean).join(" · ") || "Tidak tersedia");
        set("pilot-intent", status.candidate_ready ? "ENTRY CANDIDATE · segar" : (status.intent_state || "UNAVAILABLE"));
        set("pilot-activation", status.activation_enabled ? "Aktif" : "OFF");
        set("pilot-risk", Number.isFinite(Number(profile.risk_per_trade_pct)) ?
            Number(profile.risk_per_trade_pct) + "%" : "—");
        set("pilot-daily-stop", Number.isFinite(Number(profile.daily_loss_limit_usd)) ?
            "$" + Number(profile.daily_loss_limit_usd).toFixed(2) + " USD" : "—");
        set("pilot-order-cap", Number.isFinite(profile.max_orders_per_day) ?
            profile.max_orders_per_day + " per hari" : "Tanpa batas");
        set("pilot-position-cap", Number.isFinite(profile.max_concurrent_positions) ?
            profile.max_concurrent_positions + " posisi" : "—");
        const blockers = (status.blockers || []).map(reason => {
            const li = document.createElement("li");
            li.textContent = reason;
            return li;
        });
        if (!blockers.length) {
            const li = document.createElement("li");
            li.textContent = "Semua pemeriksaan lolos. Aktivasi DEMO eksplisit tetap diperlukan.";
            li.className = "gate-passed";
            blockers.push(li);
        }
        byId("demo-pilot-blockers").replaceChildren(...blockers);
    } catch (error) {
        chip("demo-pilot-state", "Status tidak tersedia", "warn");
        const li = document.createElement("li");
        li.textContent = "Status pilot DEMO tidak tersedia: " + error.message;
        byId("demo-pilot-blockers").replaceChildren(li);
    } finally {
        readingDemoPilotStatus = false;
    }
}
void refreshDemoPilotStatus();
setInterval(() => { void refreshDemoPilotStatus(); }, 5_000);

function renderOriginalSetup(row) {
    const article = document.createElement("article");
    article.className = "m1-scan-instrument";
    const header = document.createElement("header");
    const title = document.createElement("h3");
    title.textContent = row.symbol;
    const badge = document.createElement("span");
    badge.className = "chip info";
    badge.textContent = {PLAN: "Rencana tersedia", WAIT: "Menunggu", UNAVAILABLE: "Data belum siap"}[row.state] || row.state;
    header.append(title, badge);
    const details = document.createElement("dl");
    function field(label, value) {
        const cell = document.createElement("div");
        const term = document.createElement("dt");
        const text = document.createElement("dd");
        term.textContent = label;
        text.textContent = value;
        cell.append(term, text);
        details.append(cell);
    }
    const zone = row.entry_zone;
    const direction = {UP: "LONG", DOWN: "SHORT"}[row.direction] || "—";
    field("Arah", direction);
    field("Data dinilai", row.asof_utc ? timeLabel(row.asof_utc, true) + " WITA" : "—");
    field("Setup M5", evidence(row.setup, "—"));
    field("Pemicu M1", evidence(row.trigger, "—"));
    field("Zona entry", zone ? price(Number(zone.lower)) + " – " + price(Number(zone.upper)) : "—");
    field("SL / invalidasi", row.stop ? price(Number(row.stop)) + " · SL rencana"
        : row.invalidation ? price(Number(row.invalidation.price)) + " · invalidasi" : "—");
    if (row.break_even) field("Break-even rencana", price(Number(row.break_even.price)) + " setelah " + row.break_even.after);
    if (!row.targets?.length) field("Target TP", "Menunggu rencana valid");
    for (const leg of row.targets || []) {
        field(leg.label + " · rencana", price(Number(leg.target)) + " · " + leg.lots + " lot · R:R " + price(Number(leg.net_rr)));
    }
    if (row.demo_order) {
        field("Satu order pilot · preview", row.demo_order.lots + " lot · TP " + price(row.demo_order.target));
    }
    const reason = document.createElement("p");
    reason.textContent = (row.reasons || []).join(" ") || "Rencana dihitung dari data broker terbaru.";
    article.append(header, details, reason);
    return article;
}
let readingOriginalSetups = false;
async function refreshOriginalSetups() {
    if (readingOriginalSetups) return;
    readingOriginalSetups = true;
    try {
        const data = await api("/api/original-setups");
        originalSetups = data.setups;
        byId("original-setup-list").replaceChildren(...originalSetups.map(renderOriginalSetup));
    } catch {
        originalSetups = [];
        set("original-setup-list", "Detail setup broker belum bisa dibaca.");
    } finally {
        readingOriginalSetups = false;
    }
}
void refreshOriginalSetups();
setInterval(() => { if (!document.hidden) void refreshOriginalSetups(); }, 30_000);

async function refreshScalpResearch() {
    try {
        const scalp = await api("/api/scalp-research");
        latestScalpResearch = scalp;
        const labels = {CANDIDATE: "Kandidat selektif", WAIT: "Menunggu setup", DATA_WAIT: "Menunggu data",
            COST_WAIT: "Menunggu biaya", FILTERED: "Tersaring"};
        chip("scalp-state", labels[scalp.state] || "Tidak tersedia", scalp.state === "CANDIDATE" ? "ok" : "info");
        const contexts = {CONTINUATION: "Continuation", REVERSAL: "Reversal M15",
            TRANSITION: "Transisi", UNAVAILABLE: "H1 belum cukup"};
        set("scalp-h1", scalp.h1_bias || "—");
        set("scalp-context", contexts[scalp.market_context] || "—");
        set("scalp-m15", scalp.m15_bias || "—");
        set("scalp-m5", scalp.m5_setup || "—");
        set("scalp-m1", scalp.m1_trigger === "SWEEP_RECLAIM" ? "Sweep-reclaim" : (scalp.m1_trigger || "—"));
        set("scalp-count", Number.isInteger(scalp.sample_bars) ? scalp.patterns_60 + " / " + scalp.sample_bars : "—");
        set("scalp-rr", Number.isFinite(scalp.net_rr) ? scalp.net_rr.toFixed(2) : "—");
        set("scalp-time", scalp.asof_utc ? timeLabel(scalp.asof_utc, true) + " WITA" : "—");
        const daily = scalp.daily;
        set("scalp-frequency", daily ? "24 jam · " + daily.distinct_setups + " setup · data " +
            daily.observed_minutes + "/" + daily.window_minutes + " menit" : "Cakupan 24 jam belum tersedia.");
        const replay = daily?.selective;
        const baseline = daily?.replay;
        set("scalp-replay", replay?.state === "SIMULATED"
            ? "Simulasi selektif · " + replay.entries + " entry · " + replay.TP + " TP · " + replay.SL +
              " SL · " + replay.BE + " BE · " + replay.TIME + " batas waktu" +
              (replay.open ? " · 1 terbuka" : "") + (replay.gap ? " · " + replay.gap + " exit tak diketahui (gap)" : "") +
              " · net tertutup " + replay.net_usd.toFixed(2) + " USD"
            : "Simulasi belum tersedia. Menunggu profil biaya broker.");
        set("scalp-context-stats", baseline?.state === "SIMULATED" && baseline.by_context
            ? Object.entries(contexts).filter(([key]) => key !== "UNAVAILABLE" || baseline.by_context[key]?.entries)
                .map(([key, label]) => label + ": " + baseline.by_context[key].entries + " entry, " +
                    baseline.by_context[key].net_usd.toFixed(2) + " USD net").join(" · ") + " (aturan awal)"
            : "Simulasi per konteks belum tersedia.");
        const comparison = daily?.comparison;
        const variant = comparison?.strong_close;
        const summary = run => run.entries + " entry, " + run.net_usd.toFixed(2) +
            " USD net, drawdown " + run.max_drawdown_usd.toFixed(2) + " USD" +
            (run.profit_factor === null ? "" : ", PF " + run.profit_factor.toFixed(2));
        set("scalp-comparison", variant?.state === "SIMULATED"
            ? "Awal: " + summary(baseline) + " · Tutup M1 kuat: " + summary(variant) +
              " · Spread 2×: awal " + summary(comparison.baseline_wide_spread) +
              " / varian " + summary(comparison.strong_close_wide_spread)
            : "Perbandingan filter dan spread belum tersedia.");
        const plan = scalp.plan;
        const noPlan = scalp.state === "DATA_WAIT" ? "Data candle belum cukup atau belum segar · rencana belum dihitung." :
            (scalp.state === "COST_WAIT" ? "Belum dibuat · quote atau biaya broker belum tervalidasi." :
                "Belum dibuat · belum ada kandidat yang lolos filter.");
        set("scalp-plan", plan ? "Rencana " + scalp.direction + " · SL " + plan.sl.toFixed(2) +
            " · TP " + plan.tp.toFixed(2) + " · BE " + plan.be.toFixed(2) +
            " setelah " + plan.be_trigger.toFixed(2) + " · maks. " + plan.max_hold_bars + " candle"
            : noPlan);
        set("scalp-reason", scalp.reason || "Menunggu data broker.");
    } catch {
        latestScalpResearch = null;
        chip("scalp-state", "Tidak tersedia", "warn");
        for (const field of ["h1", "context", "m15", "m5", "m1", "count", "rr", "time"]) set("scalp-" + field, "—");
        set("scalp-frequency", "Cakupan 24 jam belum tersedia.");
        set("scalp-replay", "Simulasi belum tersedia.");
        set("scalp-context-stats", "Simulasi per konteks belum tersedia.");
        set("scalp-comparison", "Perbandingan filter dan spread belum tersedia.");
        set("scalp-plan", "Rencana scalping belum tersedia.");
        set("scalp-reason", "Status scalping belum bisa dibaca.");
    }
}
void refreshScalpResearch();
setInterval(() => { if (!document.hidden) void refreshScalpResearch(); }, 15_000);

async function refreshBridge() {
    try {
        const bridge = await api("/api/mt5");
        const names = {OFF:"Sinkronisasi OFF", STALE:"Snapshot lama",
            WAITING:"Menunggu snapshot", ERROR:"Gagal memperbarui"};
        systemStatus("system-mt5", bridge.state === "WRITTEN" ?
            "Tertulis · " + timeLabel(bridge.asof_utc, true) + " WITA" :
            (names[bridge.state] || "Tidak tersedia"), bridge.state === "WRITTEN");
        byId("system-mt5").title = bridge.error || "Status penulisan file MQL5/Files.";
    } catch {
        systemStatus("system-mt5", "Tidak tersedia", false);
    }
}

void refreshValidation();
void refreshBridge();
byId("refresh").addEventListener("click", () => { void refreshValidation(); void refreshBridge(); });
setInterval(() => {
    if (!document.hidden) { void refreshValidation(); void refreshBridge(); }
}, 20_000);

void refreshSniperWorkspace();
setInterval(() => { if (!document.hidden) void refreshSniperWorkspace(); }, 5000);
