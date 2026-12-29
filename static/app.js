const $ = (id) => document.getElementById(id);
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const num = (n) => (n == null ? "—" : Number(n).toLocaleString("id-ID"));
const rating = (n) =>
  n == null
    ? "—"
    : Number(n).toLocaleString("id-ID", {
        minimumFractionDigits: 1,
        maximumFractionDigits: 1,
      });
const date = (t) =>
  t
    ? new Date(t * 1000).toLocaleString("id-ID", {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "—";
const signed = (n) => (n == null ? "—" : (n > 0 ? "+" : "") + num(n));
const color = (n) => (n > 0 ? "positive" : n < 0 ? "negative" : "");
const delta = (s) =>
  s.review_count == null || s.baseline_count == null
    ? null
    : s.review_count - s.baseline_count;
const labels = {
  pending: "Menunggu",
  running: "Sync berjalan",
  success: "Berhasil",
  blocked: "Akses dibatasi",
  error: "Gagal",
  interrupted: "Terhenti",
};
const interval = (m) => (m % 60 === 0 ? m / 60 + " jam" : m + " menit");
let stores = [],
  current = null,
  editing = null,
  period = "daily",
  detailData = null,
  fetching = false,
  timer,
  detailSeq = 0;
async function api(path, opts = {}) {
  const response = await fetch("/api" + path, {
    ...opts,
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  const result = await response.json();
  if (!response.ok)
    throw Error(
      typeof result.detail === "string"
        ? result.detail
        : (result.detail || []).map((x) => x.msg).join("; ") || "Request gagal",
    );
  return result;
}
function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => ($("toast").hidden = true), 4500);
}
const icon = (id) =>
  `<svg aria-hidden="true" class="ico"><use href="/static/icons.svg#${id}"/></svg>`;
let view = "overview",
  activity = { hours: [], recent: [] };
function theme(mode) {
  document.documentElement.dataset.theme = mode;
  $("theme").innerHTML = icon(mode === "light" ? "moon" : "sun");
}
theme(localStorage.getItem("theme") || "dark");
$("theme").onclick = () => {
  const mode =
    document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("theme", mode);
  theme(mode);
};
document.querySelectorAll("nav button").forEach(
  (button) =>
    (button.onclick = () => {
      view = button.dataset.view;
      document
        .querySelectorAll("nav button")
        .forEach((b) => b.removeAttribute("aria-current"));
      button.setAttribute("aria-current", "page");
      $("page-title").textContent = {
        overview: "Ringkasan",
        locations: "Toko",
        activity: "Aktivitas",
      }[view];
      $("stats").hidden = view !== "overview";
      $("locations").hidden = view === "activity";
      $("activity").hidden = view === "locations";
      current = null;
      $("detail").hidden = true;
      renderStores();
      renderActivity();
    }),
);
$("filter").onchange = () => renderStores();
function renderActivity() {
  const now = new Date(),
    days = [],
    hours = new Map(activity.hours.map((h) => [h.hour, h.total]));
  let total = 0;
  for (let d = 6; d >= 0; d--) {
    const day = new Date(now);
    day.setDate(day.getDate() - d);
    const label = day.toLocaleDateString("id-ID", { weekday: "short" });
    let row = "<span>" + label + "</span>";
    for (let h = 0; h < 24; h++) {
      day.setHours(h, 0, 0, 0);
      const n = hours.get(Math.floor(day.getTime() / 3600000)) || 0;
      total += n;
      const info =
        day.toLocaleString("id-ID", {
          day: "numeric",
          month: "short",
          hour: "2-digit",
          minute: "2-digit",
        }) +
        " · " +
        n +
        " sync berhasil";
      row += `<i title="${info}" class="${day > now ? "future" : "l" + (n >= 10 ? 4 : n >= 5 ? 3 : n >= 2 ? 2 : n)}"></i>`;
    }
    days.push(row);
  }
  $("calendar").innerHTML =
    "<span></span>" +
    Array.from(
      { length: 24 },
      (_, i) =>
        "<span>" + (i % 3 ? "" : String(i).padStart(2, "0")) + "</span>",
    ).join("") +
    days.join("");
  $("sync-count").textContent = num(total) + " sync berhasil";
  $("recent").innerHTML =
    activity.recent
      .slice(0, view === "activity" ? 20 : 4)
      .map(
        (r) =>
          `<button data-id="${r.store_id}" data-action="detail" class="event ${r.status}">${icon(r.status === "success" ? "circle-check" : "circle-x")}<span>${esc(r.name)}<small>${esc(labels[r.status] || r.status)}</small></span><time>${esc(date(r.finished_at))}</time></button>`,
      )
      .join("") || '<p class="blank">Belum ada aktivitas sync.</p>';
}
function stat(title, value, desc = "", cls = "", symbol = "") {
  return `<div class="stat"><div class="stat-name">${symbol ? icon(symbol) : ""}${esc(title)}</div><div class="stat-value ${cls}">${esc(value)}</div><p>${esc(desc)}</p></div>`;
}
function storeRow(s) {
  const status =
    s.status === "running"
      ? "running"
      : s.forced
        ? "pending"
        : !s.enabled && s.status !== "blocked"
          ? "paused"
          : s.status;
  const action = (key, label, symbol, disabled = false) =>
    `<button class="${key}" data-id="${s.id}" data-action="${key}" title="${label}" aria-label="${label}" ${disabled ? "disabled" : ""}>${icon(symbol)}${key === "sync" ? "Sync" : ""}</button>`;
  return `<tr class="${current === s.id ? "active" : ""}">
 <td><div class="place"><span class="pin">${icon("map-pin")}</span><div><button class="name-btn" data-action="detail" data-id="${s.id}">${esc(s.name)}</button><small>Setiap ${interval(s.interval_minutes)}</small></div></div></td>
 <td data-label="Rating"><span class="star">${icon("star")}</span> ${rating(s.rating)}</td>
 <td data-label="Ulasan">${num(s.review_count)}</td><td data-label="Perubahan" class="${color(delta(s))}">${signed(delta(s))}</td>
 <td data-label="Status"><span class="tag ${status}" title="${esc(s.last_error || "")}">${status === "paused" ? "Dijeda" : esc(labels[status] || status)}</span></td>
 <td data-label="Sync berikutnya">${!s.enabled ? "—" : s.status === "running" ? "Sedang sync" : esc(date(s.next_run))}</td>
 <td><div class="actions">${action("sync", "Sync sekarang", "refresh-cw", s.status === "running" || s.forced)}${action("toggle", s.enabled ? "Jeda" : "Lanjutkan", s.enabled ? "pause" : "play")}${action("edit", "Edit", "pencil")}${action("delete", "Hapus", "trash-2")}</div></td></tr>`;
}
function renderStores() {
  const synced = stores.filter((s) => s.review_count != null),
    rated = synced.filter((s) => s.rating != null);
  const total = synced.reduce((n, s) => n + s.review_count, 0),
    growth = synced.reduce((n, s) => n + (delta(s) || 0), 0);
  $("count").textContent = stores.length;
  $("stats").innerHTML =
    stat(
      "Total toko",
      num(stores.length),
      stores.filter((s) => s.enabled).length + " aktif",
      "",
      "store",
    ) +
    stat(
      "Total ulasan",
      synced.length ? num(total) : "—",
      "Dari " + synced.length + " toko",
      "",
      "messages-square",
    ) +
    stat(
      "Rating rata-rata",
      rated.length
        ? rating(rated.reduce((a, s) => a + s.rating, 0) / rated.length)
        : "—",
      "Dari 5 bintang",
      "",
      "star",
    ) +
    stat(
      "Pertumbuhan",
      synced.length ? signed(growth) : "—",
      "Sejak snapshot pertama",
      color(growth),
      "trending-up",
    );
  const q = $("search").value.trim().toLowerCase(),
    filter = $("filter").value;
  const list = stores.filter(
    (s) =>
      s.name.toLowerCase().includes(q) &&
      (!filter ||
        (filter === "enabled"
          ? s.enabled
          : filter === "paused"
            ? !s.enabled
            : ["error", "blocked", "interrupted"].includes(s.status))),
  );
  $("empty").hidden = stores.length !== 0;
  const html = list.length
    ? list.map(storeRow).join("")
    : stores.length
      ? '<tr><td class="blank" colspan="7">Toko tidak ditemukan.</td></tr>'
      : "";
  if (
    $("stores").innerHTML !== html &&
    !$("stores").contains(document.activeElement)
  )
    $("stores").innerHTML = html;
}
async function refresh() {
  if (fetching) return;
  fetching = true;
  try {
    [stores, activity] = await Promise.all([api("/stores"), api("/activity")]);
    $("connection").textContent = "Terhubung";
    $("connection").className = "online";
    renderStores();
    renderActivity();
    if (current != null) {
      const s = stores.find((x) => x.id === current);
      if (s) await loadDetail(s);
      else {
        current = null;
        $("detail").hidden = true;
      }
    }
  } catch (e) {
    $("connection").textContent = "Terputus";
    $("connection").className = "";
    toast(e.message);
  } finally {
    fetching = false;
  }
}
function openForm(s = null) {
  editing = s?.id ?? null;
  $("form-title").textContent = s ? "Edit toko" : "Tambah toko";
  $("name").value = s?.name || "";
  $("url").value = s?.url || "";
  $("url").readOnly = !!s?.last_sync;
  const m = s?.interval_minutes || 360;
  $("unit").value = m % 60 === 0 ? "60" : "1";
  $("interval").value = m / Number($("unit").value);
  $("form-error").textContent = "";
  $("modal").showModal();
}
$("add").onclick = $("empty-add").onclick = () => openForm();
$("close").onclick = $("cancel").onclick = () => $("modal").close();
$("search").oninput = renderStores;
$("form").onsubmit = async (e) => {
  e.preventDefault();
  const m = Number($("interval").value) * Number($("unit").value);
  if (!Number.isInteger(m) || m < 5 || m > 43200) {
    $("form-error").textContent = "Interval harus 5–43.200 menit.";
    return;
  }
  $("save").disabled = true;
  try {
    const body = {
      name: $("name").value,
      url: $("url").value,
      interval_minutes: m,
    };
    const response = await api("/stores" + (editing ? "/" + editing : ""), {
      method: editing ? "PUT" : "POST",
      body: JSON.stringify(body),
    });
    $("modal").close();
    toast(
      editing
        ? "Toko diperbarui."
        : "Toko ditambahkan. Sync pertama dijadwalkan.",
    );
    if (response.id) current = response.id;
    await refresh();
  } catch (e) {
    $("form-error").textContent = e.message;
  } finally {
    $("save").disabled = false;
  }
};
$("recent").onclick = $("stores").onclick = async (e) => {
  const b = e.target.closest("[data-action]");
  if (!b) return;
  const i = Number(b.dataset.id);
  const s = stores.find((x) => x.id === i);
  if (!s) return;
  const action = b.dataset.action;
  b.blur();
  if (action === "edit") {
    openForm(s);
    return;
  }
  if (action === "detail") {
    current = i;
    renderStores();
    try {
      await loadDetail(s);
      $("detail").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      toast(e.message);
    }
    return;
  }
  if (action === "delete" && !confirm("Hapus toko dan seluruh riwayatnya?"))
    return;
  if (
    action === "toggle" &&
    !s.enabled &&
    s.status === "blocked" &&
    !confirm(
      "Pastikan akses dan izin pengambilan data sudah sesuai sebelum melanjutkan. Resume?",
    )
  )
    return;
  b.disabled = true;
  try {
    if (action === "sync") {
      await api("/stores/" + i + "/sync", { method: "POST" });
      toast("Sync dimasukkan ke antrean.");
    }
    if (action === "toggle") {
      await api("/stores/" + i + "/enabled", {
        method: "PATCH",
        body: JSON.stringify({ enabled: !s.enabled }),
      });
      toast(s.enabled ? "Automation dijeda." : "Automation dilanjutkan.");
    }
    if (action === "delete") {
      await api("/stores/" + i, { method: "DELETE" });
      toast("Toko dihapus.");
    }
    await refresh();
  } catch (e) {
    toast(e.message);
  } finally {
    b.disabled = false;
  }
};
function periodKey(t, p) {
  const d = new Date(t * 1000);
  if (p === "weekly") {
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  }
  const y = d.getFullYear(),
    m = String(d.getMonth() + 1).padStart(2, "0"),
    day = String(d.getDate()).padStart(2, "0");
  return p === "monthly" ? y + "-" + m : y + "-" + m + "-" + day;
}
function chart(snapshots) {
  const grouped = new Map();
  for (const s of snapshots) grouped.set(periodKey(s.captured_at, period), s);
  const all = [...grouped.values()];
  const rows = all.slice(-90);
  if (!rows.length) {
    $("chart").innerHTML =
      '<div class="chart-empty">Belum ada snapshot yang berhasil.</div>';
    return;
  }
  const W = Math.max(340, $("chart").clientWidth),
    H = 250,
    left = 62,
    right = 25,
    top = 18,
    bottom = 36,
    values = rows.map((s) => s.review_count);
  const min = Math.max(
      0,
      Math.min(...values) -
        Math.max(
          1,
          Math.ceil((Math.max(...values) - Math.min(...values)) * 0.1),
        ),
    ),
    max = Math.max(min + 1, Math.max(...values) + 1);
  const x = (i) =>
    rows.length === 1
      ? (left + W - right) / 2
      : left + (i * (W - left - right)) / (rows.length - 1);
  const y = (v) => top + ((max - v) / (max - min)) * (H - top - bottom);
  let svg =
    '<svg viewBox="0 0 ' +
    W +
    " " +
    H +
    '" role="img" aria-label="Grafik historis total review">';
  const ticks = [
    ...new Set(
      Array.from({ length: 5 }, (_, i) =>
        Math.round(min + ((max - min) * i) / 4),
      ),
    ),
  ];
  for (const v of ticks) {
    svg +=
      '<line x1="' +
      left +
      '" x2="' +
      (W - right) +
      '" y1="' +
      y(v) +
      '" y2="' +
      y(v) +
      '" stroke="var(--line)"/><text x="' +
      (left - 9) +
      '" y="' +
      (y(v) + 4) +
      '" text-anchor="end" font-size="11" fill="var(--muted)">' +
      num(v) +
      "</text>";
  }
  const points = rows.map((r, i) => x(i) + "," + y(r.review_count)).join(" ");
  if (rows.length > 1) {
    svg +=
      '<polygon points="' +
      x(0) +
      "," +
      (H - bottom) +
      " " +
      points +
      " " +
      x(rows.length - 1) +
      "," +
      (H - bottom) +
      '" fill="var(--area)"/><polyline points="' +
      points +
      '" fill="none" stroke="var(--blue)" stroke-width="3" stroke-linejoin="round"/>';
  }
  rows.forEach((r, i) => {
    const point = x(i),
      label = periodKey(r.captured_at, period);
    svg +=
      '<circle cx="' +
      point +
      '" cy="' +
      y(r.review_count) +
      '" r="3.5" fill="var(--blue)"><title>' +
      esc(label) +
      ": " +
      num(r.review_count) +
      " review</title></circle>";
    if (
      i === 0 ||
      i === rows.length - 1 ||
      i % Math.ceil(rows.length / (W < 550 ? 2 : 5)) === 0
    ) {
      svg +=
        '<text x="' +
        point +
        '" y="' +
        (H - 10) +
        '" text-anchor="' +
        (i === 0 && rows.length > 1
          ? "start"
          : i === rows.length - 1 && rows.length > 1
            ? "end"
            : "middle") +
        '" font-size="11" fill="var(--muted)">' +
        esc(label) +
        "</text>";
    }
  });
  $("chart").innerHTML =
    svg +
    "</svg>" +
    (all.length > 90 ? "<p>Menampilkan 90 periode terakhir.</p>" : "");
}
async function loadDetail(s) {
  const seq = ++detailSeq;
  const d = await api("/stores/" + s.id);
  if (current !== s.id || seq !== detailSeq) return;
  detailData = d;
  $("detail").hidden = false;
  $("detail-name").textContent = s.name;
  $("detail-sub").textContent = s.last_sync
    ? "Snapshot terakhir: " + date(s.last_sync)
    : "Menunggu snapshot pertama";
  $("maps-link").href = s.url;
  const diff = delta(s),
    pct =
      s.baseline_count > 0 && diff != null
        ? ((diff / s.baseline_count) * 100).toFixed(1) + "%"
        : "—";
  $("detail-stats").innerHTML =
    stat("Baseline", num(s.baseline_count), date(s.baseline_at)) +
    stat("Total ulasan", num(s.review_count), date(s.last_sync)) +
    stat("Perubahan bersih", signed(diff), pct, color(diff)) +
    stat("Rating kini", rating(s.rating), "Bintang dari 5");
  chart(d.snapshots);
  $("history").innerHTML = d.snapshots.length
    ? d.snapshots
        .map((r, i) => ({
          ...r,
          change: i ? r.review_count - d.snapshots[i - 1].review_count : null,
        }))
        .slice(-15)
        .reverse()
        .map(
          (r) =>
            "<tr><td>" +
            esc(date(r.captured_at)) +
            "</td><td>" +
            rating(r.rating) +
            "</td><td>" +
            num(r.review_count) +
            '</td><td class="' +
            color(r.change) +
            '">' +
            signed(r.change) +
            "</td></tr>",
        )
        .join("")
    : '<tr><td colspan="4">Belum ada data.</td></tr>';
  $("logs").innerHTML = d.runs.length
    ? d.runs
        .slice(0, 8)
        .map(
          (r) =>
            '<div class="log"><span class="tag ' +
            esc(r.status) +
            '">' +
            esc(labels[r.status] || r.status) +
            '</span> <span class="sub">' +
            esc(date(r.finished_at)) +
            "</span><p>" +
            esc(r.message || "Snapshot berhasil disimpan.") +
            "</p></div>",
        )
        .join("")
    : '<div class="log-empty">Belum ada log.</div>';
}
$("period").onclick = (e) => {
  const b = e.target.closest("[data-period]");
  if (!b) return;
  period = b.dataset.period;
  document
    .querySelectorAll("#period button")
    .forEach((x) => x.classList.toggle("selected", x === b));
  if (detailData) chart(detailData.snapshots);
};
refresh();
setInterval(refresh, 5000);
