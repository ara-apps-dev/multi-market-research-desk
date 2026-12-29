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
    scalping: {focus: ["15m", "5m", "1m"], note: "Scalping: sorot M15/M5 dan M1. Ini belum memakai aturan entry scalping terpisah; status tetap dari engine entry saat ini."},
    intraday: {focus: ["1h", "15m", "5m"], note: "Day trade: sorot H1/M15 dan M5. Ini belum memakai aturan entry day trade terpisah; status tetap dari engine entry saat ini."},
    swing: {focus: [], note: "Swing belum dapat dinilai: feed saat ini hanya menyediakan H1/M15/M5/M1, belum H4 dan D1."},
    position: {focus: [], note: "Daily/position belum dapat dinilai: feed D1/H4/W1 belum tersedia."},
};
let snapshot = null;
let runtime = null;
let asking = false;
let refreshing = false;
let publishVersion = 0;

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

function framesLabel(values) {
    if (!values?.length) return "Tidak ada";
    return orderedFrames.filter(([key]) => values.includes(key)).map(([, name]) => name).join(", ");
}

function evidence(event, fallback) {
    return event ? event.type + " · " + timeLabel(event.confirmed_at_utc, true) : fallback;
}

function renderSnapshot(value, error) {
    snapshot = value;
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

function drawChart() {
    const canvas = byId("chart");
    const placeholder = byId("chart-empty");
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

function drawXauChart(points = []) {
    const canvas = byId("xau-chart");
    const placeholder = byId("xau-chart-empty");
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

function appendChat(text, kind) {
    const chat = byId("chat");
    chat.querySelector(".chat-empty")?.remove();
    const line = document.createElement("p");
    line.className = "chat-" + kind;
    line.textContent = text;
    chat.append(line);
    while (chat.children.length > 20) chat.firstElementChild.remove();
    chat.scrollTop = chat.scrollHeight;
}

async function submit(question) {
    if (!question || asking) return;
    const symbol = byId("question-symbol").value;
    asking = true;
    byId("question").value = "";
    byId("send").disabled = true;
    document.querySelectorAll("[data-question]").forEach(button => button.disabled = true);
    appendChat(question, "user");
    renderRuntime();
    try {
        const result = await api("/api/ask", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({question, symbol}),
        });
        publishVersion++;
        if (result.snapshot?.symbol === "XAU/USD") renderXauAnalysis(result.snapshot);
        else renderSnapshot(result.snapshot);
        appendChat(result.answer, "answer");
    } catch (error) {
        if (error.decision === "SKIP") {
            publishVersion++;
            renderSnapshot(null, error.message);
        }
        appendChat(error.message, "error");
    } finally {
        asking = false;
        byId("send").disabled = false;
        document.querySelectorAll("[data-question]").forEach(button => button.disabled = false);
        void refreshRuntime();
    }
}

byId("refresh").addEventListener("click", () => { void refresh(); void refreshRuntime(); });
byId("analysis-profile").addEventListener("change", renderProfile);
renderProfile();
byId("chat-form").addEventListener("submit", event => {
    event.preventDefault();
    void submit(byId("question").value.trim());
});
document.querySelectorAll("[data-question]").forEach(button => {
    button.addEventListener("click", () => void submit(button.dataset.question));
});
new ResizeObserver(drawChart).observe(byId("chart").parentElement);
void refresh();
void refreshRuntime();
void refreshSources();
void refreshXauAnalysis();
setInterval(() => { if (!document.hidden) void refresh(); }, 30_000);
setInterval(() => { if (!document.hidden) void refreshRuntime(); }, 6_000);
setInterval(() => { if (!document.hidden) void refreshSources(); }, 60_000);
setInterval(() => { if (!document.hidden) void refreshXauAnalysis(); }, 30_000);

const roleInfo = {
    data: ["Data BTC/USD", "Memeriksa candle"],
    zone: ["Analis Zona", "Menghitung zona"],
    entry: ["Pemeriksa Entry", "Memeriksa setup"],
    qwen: ["Qwen Lokal", "Menyusun jawaban"],
};
const breakPlaces = {
    coffee: ["Mesin kopi", "Ngopi sebentar"],
    water: ["Dispenser", "Minum air"],
    snack: ["Camilan", "Ambil camilan"],
    stretch: ["Mat rehat", "Peregangan"],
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

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let pollingActivity = false;
let breakPlan = null;
let activeRoles = new Set();
let activeTrip = null;
const usedBreakPlans = new Set();

async function refreshBreakPlan() {
    if (document.hidden) return;
    try {
        breakPlan = await api("/api/idle-plan");
        set("break-director", breakPlan.source === "Qwen Lokal" ?
            "Giliran dan tujuan rehat dipilih Qwen Lokal." :
            breakPlan.source === "Rotasi siaga" ? "Rotasi jeda siaga aktif; Qwen belum tersedia." :
            "Qwen sedang menyiapkan giliran rehat.");
        maybeStartBreakTrip();
    } catch {
        set("break-director", "Fasilitas rehat tersedia saat Qwen lokal aktif.");
    }
}

function updateWalkerDepth(walker, point) {
    const floor = walker.parentElement;
    if (!floor?.classList.contains("room-floor")) return;
    const floorRect = floor.getBoundingClientRect();
    const walkerWidth = walker.offsetWidth || 66;
    const walkerHeight = walker.offsetHeight || 82;
    const centerX = point.x + walkerWidth / 2;
    const centerY = point.y + walkerHeight / 2;
    const nearbyTables = [...floor.querySelectorAll(".worktable")].map(table => {
        const rect = table.getBoundingClientRect();
        const left = rect.left - floorRect.left;
        const top = rect.top - floorRect.top;
        const horizontalGap = Math.max(left - centerX, centerX - (left + rect.width), 0);
        const verticalGap = Math.max(top - centerY, centerY - (top + rect.height), 0);
        return {horizontalGap, verticalGap, centerY: top + rect.height / 2};
    }).filter(table => table.horizontalGap < walkerWidth * 0.7)
        .sort((a, b) => a.verticalGap - b.verticalGap);
    const nearest = nearbyTables[0];
    walker.classList.toggle("front-of-table", !nearest || centerY >= nearest.centerY);
}

function moveWalkerTo(walker, point, duration, trip, returning = false) {
    if (trip.cancelled && !returning) return Promise.resolve();
    const left = Number.parseFloat(walker.style.left) || 0;
    const top = Number.parseFloat(walker.style.top) || 0;
    updateWalkerDepth(walker, {x: left, y: top});
    const dx = point.x - left;
    const dy = point.y - top;
    if (Math.hypot(dx, dy) < 1) return Promise.resolve();
    const horizontal = Math.abs(dx);
    const vertical = Math.abs(dy);
    const diagonal = Math.min(horizontal, vertical) >= Math.max(horizontal, vertical) * 0.4;
    const side = dx < 0 ? "left" : "right";
    const depth = dy < 0 ? "up" : "down";
    walker.dataset.direction = diagonal ? depth + "-" + side : vertical > horizontal ? depth : side;
    const animation = walker.animate([
        {left: left + "px", top: top + "px"},
        {left: point.x + "px", top: point.y + "px"},
    ], {duration, easing: "linear", fill: "forwards"});
    trip.animation = animation;
    let depthFrame;
    const syncDepth = () => {
        const progress = animation.effect.getComputedTiming().progress ?? 0;
        updateWalkerDepth(walker, {x: left + dx * progress, y: top + dy * progress});
        depthFrame = requestAnimationFrame(syncDepth);
    };
    depthFrame = requestAnimationFrame(syncDepth);
    return animation.finished.then(() => {
        walker.style.left = point.x + "px";
        walker.style.top = point.y + "px";
        updateWalkerDepth(walker, point);
    }).catch(() => {}).finally(() => {
        cancelAnimationFrame(depthFrame);
        animation.cancel();
    });
}

async function followPath(walker, route, trip, duration = 1500, returning = false) {
    const distance = route.reduce((sum, point, index) => {
        const before = index ? route[index - 1] : {x: Number.parseFloat(walker.style.left) || 0,
            y: Number.parseFloat(walker.style.top) || 0};
        return sum + Math.hypot(point.x - before.x, point.y - before.y);
    }, 0) || 1;
    for (const point of route) {
        if (trip.cancelled && !returning) break;
        const before = {x: Number.parseFloat(walker.style.left) || 0,
            y: Number.parseFloat(walker.style.top) || 0};
        const part = Math.hypot(point.x - before.x, point.y - before.y) / distance;
        await moveWalkerTo(walker, point, Math.max(95, duration * part), trip, returning);
        if (!returning) trip.visited.push(point);
    }
}

function breakRoute(start, target, desk, floor, breakArea, walkerWidth, walkerHeight) {
    const floorRect = floor.getBoundingClientRect();
    const originX = floorRect.left + floor.clientLeft;
    const originY = floorRect.top + floor.clientTop;
    const table = desk.querySelector(".worktable").getBoundingClientRect();
    const areaRect = breakArea.getBoundingClientRect();
    const aisleX = (floor.clientWidth - walkerWidth) / 2;
    const farEdge = floor.clientWidth - walkerWidth;
    const breakLeft = areaRect.left - originX;
    const breakRight = areaRect.right - originX;
    const sideX = target.x < aisleX
        ? Math.max(0, breakLeft / 2 - walkerWidth / 2)
        : Math.min(farEdge, (breakRight + floor.clientWidth - walkerWidth) / 2);
    // Waypoints describe the walker box, so subtract its height from floor contact points.
    const exitY = Math.max(-walkerHeight + 12, table.top - originY - walkerHeight - 6);
    const crossY = areaRect.top - originY - walkerHeight - 9;
    const frontY = target.y + 26;
    const corners = [
        start,
        {x: start.x, y: exitY},
        {x: aisleX, y: exitY},
        {x: aisleX, y: crossY},
        {x: sideX, y: crossY},
        {x: sideX, y: frontY},
        {x: target.x, y: frontY},
        target,
    ];
    const stepToward = (corner, neighbor) => {
        const distance = Math.hypot(neighbor.x - corner.x, neighbor.y - corner.y);
        const fraction = distance ? Math.min(12 / distance, 0.3) : 0;
        return {x: corner.x + (neighbor.x - corner.x) * fraction,
            y: corner.y + (neighbor.y - corner.y) * fraction};
    };
    return corners.slice(1, -1).flatMap((corner, index) => [
        stepToward(corner, corners[index]),
        stepToward(corner, corners[index + 2]),
    ]).concat(target);
}

function pauseAtBreak(trip, duration) {
    return new Promise(resolve => {
        const started = performance.now();
        const check = () => {
            if (trip.cancelled || performance.now() - started >= duration) resolve();
            else setTimeout(check, 160);
        };
        check();
    });
}

async function startBreakTrip(plan) {
    if (activeTrip || !plan || reduceMotion || document.hidden ||
        usedBreakPlans.has(plan.sequence) || activeRoles.has(plan.role) || !breakPlaces[plan.destination]) return;
    const desk = document.querySelector("[data-role=\"" + plan.role + "\"]");
    const stop = document.querySelector("[data-break-destination=\"" + plan.destination + "\"]");
    const floor = document.querySelector(".room-floor");
    const breakArea = document.querySelector(".break-room-area");
    const station = desk?.querySelector(".station");
    const walker = desk?.querySelector(".walker");
    if (!desk || !stop || !floor || !breakArea || !station || !walker) return;

    usedBreakPlans.add(plan.sequence);
    activeTrip = {role: plan.role, destination: plan.destination, cancelled: false, animation: null, visited: []};
    const trip = activeTrip;
    const floorRect = floor.getBoundingClientRect();
    const originX = floorRect.left + floor.clientLeft;
    const originY = floorRect.top + floor.clientTop;
    const walkerRect = walker.getBoundingClientRect();
    const stopRect = stop.getBoundingClientRect();
    const furnitureRect = (stop.closest(".break-zone") || stop).getBoundingClientRect();
    const start = {x: walkerRect.left - originX, y: walkerRect.top - originY};
    const target = {
        x: stopRect.left - originX + (stopRect.width - walkerRect.width) / 2,
        y: furnitureRect.bottom - originY - walkerRect.height + 13,
    };
    const route = breakRoute(start, target, desk, floor, breakArea, walkerRect.width, walkerRect.height);

    desk.dataset.idle = "walk";
    set("activity-" + plan.role, "Jalan ke " + breakPlaces[plan.destination][0].toLowerCase());
    const style = getComputedStyle(desk);
    walker.style.setProperty("--station-dark", style.getPropertyValue("--station-dark").trim());
    walker.style.setProperty("--skin", style.getPropertyValue("--skin").trim());
    walker.classList.add("in-common-room", "getting-up");
    walker.dataset.direction = "down";
    walker.classList.add("sprite-" + plan.role);
    walker.style.left = start.x + "px";
    walker.style.top = start.y + "px";
    walker.style.bottom = "auto";
    walker.style.transform = "none";
    floor.classList.add("has-walker");
    floor.append(walker);
    stop.classList.add("is-destination");
    try {
        await pauseAtBreak(trip, 380);
        walker.classList.replace("getting-up", "travelling");
        await followPath(walker, route, trip, 4100);
        if (!trip.cancelled) {
            walker.classList.remove("travelling");
            walker.classList.add("at-" + plan.destination);
            set("activity-" + plan.role, breakPlaces[plan.destination][1]);
            set("room-live", roleInfo[plan.role][0] + " rehat di " + breakPlaces[plan.destination][0].toLowerCase());
            await pauseAtBreak(trip, plan.destination === "stretch" ? 3600 : 3000);
        }
        walker.classList.remove("at-" + plan.destination);
        walker.classList.add("travelling");
        if (trip.visited.length) {
            set("activity-" + plan.role, "Kembali ke meja");
            await followPath(walker, trip.visited.slice(0, -1).reverse().concat(start), trip,
                trip.cancelled ? 2100 : 3800, true);
        }
        walker.classList.replace("travelling", "sitting-down");
        await pauseAtBreak(trip, 330);
    } finally {
        trip.animation?.cancel();
        walker.classList.remove("in-common-room", "travelling", "front-of-table", "at-" + plan.destination, "getting-up", "sitting-down",
            "sprite-" + plan.role);
        walker.removeAttribute("style");
        delete walker.dataset.direction;
        station.append(walker);
        floor.classList.remove("has-walker");
        stop.classList.remove("is-destination");
        desk.dataset.idle = "rest";
        set("activity-" + plan.role, activeRoles.has(plan.role) ? roleInfo[plan.role][1] : "Siaga");
        activeTrip = null;
    }
}

function maybeStartBreakTrip() {
    if (breakPlan) void startBreakTrip(breakPlan);
}

async function refreshActivity() {
    if (pollingActivity || document.hidden) return;
    pollingActivity = true;
    try {
        const activity = await api("/api/activity");
        activeRoles = new Set(activity.active);
        let activeCount = 0;
        for (const desk of document.querySelectorAll("[data-role]")) {
            const role = desk.dataset.role;
            const active = activity.active.includes(role);
            const last = activity.recent.find(event => event.role === role);
            if (active) activeCount++;
            desk.classList.toggle("working", active);
            if (activeTrip?.role === role) {
                desk.dataset.idle = "walk";
                if (active) {
                    activeTrip.cancelled = true;
                    set("activity-" + role, "Kembali ke meja");
                }
                continue;
            }
            if (active) {
                delete desk.dataset.idle;
                set("activity-" + role, roleInfo[role][1]);
                continue;
            }
            if (last?.outcome === "error") {
                desk.dataset.idle = "rest";
                set("activity-" + role, "Siaga · perlu diperiksa");
            } else {
                const idle = deskRestActivity(role);
                desk.dataset.idle = idle;
                set("activity-" + role, deskRestLabels[idle] || "Siaga");
            }
        }
        if (!activeTrip) set("room-live", activeCount ? activeCount + " meja bekerja" : "Semua meja siaga");
        maybeStartBreakTrip();
        const last = activity.recent[0];
        set("room-last", last ? roleInfo[last.role][0] + " · " +
            (last.outcome === "error" ? "perlu diperiksa" : "selesai") + " · " +
            timeLabel(last.at, true) + " WITA" : "Belum ada aktivitas baru.");
    } catch {
        document.querySelectorAll("[data-role]").forEach(desk => {
            desk.classList.remove("working");
            if (activeTrip?.role === desk.dataset.role) return;
            delete desk.dataset.idle;
            set("activity-" + desk.dataset.role, "Status tidak tersedia");
        });
        set("room-live", "Aktivitas tidak tersedia");
        set("room-last", "Menunggu koneksi lokal.");
    } finally {
        pollingActivity = false;
    }
}
void refreshActivity();
setInterval(() => { void refreshActivity(); }, 800);
void refreshBreakPlan();
setInterval(() => { void refreshBreakPlan(); }, 3_000);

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
        byId("original-setup-list").replaceChildren(...data.setups.map(renderOriginalSetup));
    } catch {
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
        set("scalp-plan", plan ? "Rencana " + scalp.direction + " · SL " + plan.sl.toFixed(2) +
            " · TP " + plan.tp.toFixed(2) + " · BE " + plan.be.toFixed(2) +
            " setelah " + plan.be_trigger.toFixed(2) + " · maks. " + plan.max_hold_bars + " candle"
            : "Rencana SL, TP, dan BE akan muncul ketika kandidat lolos.");
        set("scalp-reason", scalp.reason || "Menunggu data broker.");
    } catch {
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
