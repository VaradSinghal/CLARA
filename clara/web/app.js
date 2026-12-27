const $ = (id) => document.getElementById(id);
const format = (x) => Number(x).toLocaleString();
const labels = {
  patients: "Patients",
  conditions: "Conditions",
  medications: "Medications",
  observations: "Observations",
};
const pageNames = {
  overview: "Overview",
  quality: "Data quality",
  cohort: "Cohort builder",
  privacy: "Privacy tests",
  receipt: "Research receipt",
};
let latest = null,
  officialCriteria = null,
  officialResult = null;
function el(tag, text, cls) {
  let e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function openPage(page) {
  document.querySelectorAll(".page").forEach((e) => (e.hidden = e.id !== page));
  document.querySelectorAll("nav button").forEach((e) => {
    e.classList.toggle("active", e.dataset.page === page);
    if (e.dataset.page === page) e.setAttribute("aria-current", "page");
    else e.removeAttribute("aria-current");
  });
  $("page-title").textContent = pageNames[page];
}
document
  .querySelectorAll("[data-page]")
  .forEach((b) => b.addEventListener("click", () => openPage(b.dataset.page)));
async function json(url, opts) {
  let r = await fetch(url, opts);
  let data = await r.json();
  if (!r.ok) throw new Error(data.detail || "Request failed");
  return data;
}
const post = (q) =>
  json("/api/cohort", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(q),
  });
function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}
function tableRow(target, values) {
  let tr = el("tr");
  for (let v of values) tr.append(el("td", String(v)));
  $(target).append(tr);
}
function describe(q) {
  const terms = [];
  if (q.diagnosis_code)
    terms.push(
      q.diagnosis_code === "44054006"
        ? "Type 2 diabetes"
        : "SNOMED " + q.diagnosis_code,
    );
  if (q.drug) terms.push(q.drug);
  if (q.min_age_at_first_drug != null)
    terms.push("age ≥ " + q.min_age_at_first_drug + " at first prescription");
  if (q.lab_code)
    terms.push(
      (q.lab_code === "4548-4" ? "HbA1c" : "Lab " + q.lab_code) +
        " " +
        { gt: ">", gte: "≥", lt: "<", lte: "≤", eq: "=" }[q.lab_comparator] +
        " " +
        q.lab_value +
        " " +
        (units[q.lab_code] || "") +
        (q.lab_after_first_drug ? " on a later day" : ""),
    );
  return terms.join(" · ");
}
const units = {};
function keepReceipt(r) {
  if (r.status === "released") {
    latest = r.receipt;
    const summary = $("receipt-summary");
    summary.replaceChildren();
    for (const [label, value] of [
      ["Eligible patients", format(r.count)],
      ["Criteria", describe(latest.criteria)],
      ["Generated", new Date(latest.generated_at).toLocaleString()],
      ["Pipeline", latest.pipeline_version],
      ["Dataset SHA-256", latest.dataset_sha256],
      ["Receipt SHA-256", latest.receipt_sha256],
    ]) {
      let row = el("div");
      row.append(el("dt", label), el("dd", value));
      summary.append(row);
    }
    $("receipt-content").textContent = JSON.stringify(latest, null, 2);
    $("download").disabled = false;
  }
}
function showResult(r, count, state) {
  $(count).textContent = r.status === "released" ? format(r.count) : "—";
  $(state).textContent =
    r.status === "released" ? "eligible patients" : "Result suppressed";
  keepReceipt(r);
}
function applyOfficial() {
  if (!officialCriteria) return;
  let f = $("query-form");
  for (let [key, value] of Object.entries(officialCriteria)) {
    let target = f.elements.namedItem(key);
    if (typeof value === "boolean") target.checked = value;
    else target.value = value;
  }
}
async function init() {
  try {
    let cat = await json("/api/catalog");
    officialCriteria = cat.official_query;
    for (let drug of cat.drugs) {
      let o = el("option", drug);
      o.value = drug;
      $("drugs").append(o);
    }
    for (let lab of cat.numeric_labs) {
      units[lab.code] = lab.unit;
      let o = el(
        "option",
        (lab.code === "4548-4" ? "HbA1c · " : "") + lab.code + " · " + lab.unit,
      );
      o.value = lab.code;
      $("labs").append(o);
    }
    applyOfficial();
    let status = await json("/api/status");
    $("connection").textContent = status.ready
      ? "●  Dataset ready"
      : "Dataset not built";
    $("connection").classList.toggle("offline", !status.ready);
    if (!status.ready) {
      notice("Run the local pipeline before querying.");
      return;
    }
    let report = await json("/api/quality");
    if (cat.examples) configureDemo(cat.examples);
    drawQuality(report);
    let result = await json("/api/official");
    officialResult = result;
    $("criteria").textContent = describe(officialCriteria);
    showResult(result, "official-count", "official-state");
    showResult(result, "query-count", "query-state");
  } catch (e) {
    notice(e.message);
    $("connection").textContent = "Unavailable";
    $("connection").classList.add("offline");
  }
}
$("reset").addEventListener("click", applyOfficial);
$("query-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  let f = new FormData(e.target),
    q = {};
  for (let k of ["diagnosis_code", "drug", "lab_code"]) {
    if (f.get(k)) q[k] = f.get(k);
  }
  if (q.drug && f.get("min_age_at_first_drug") !== "")
    q.min_age_at_first_drug = Number(f.get("min_age_at_first_drug"));
  if (q.lab_code) {
    q.lab_comparator = f.get("lab_comparator");
    if (f.get("lab_value") === "") {
      notice("Enter a lab threshold.");
      return;
    }
    q.lab_value = Number(f.get("lab_value"));
    q.lab_after_first_drug = f.has("lab_after_first_drug") && Boolean(q.drug);
  }
  const run = ++revision;
  $("criteria").textContent = describe(q);
  $("query-count").textContent = "—";
  $("query-detail").textContent = "";
  try {
    notice("");
    $("query-state").textContent = "Running query…";
    let result = await post(q);
    if (run !== revision) return;
    showResult(result, "query-count", "query-state");
    $("query-detail").textContent =
      result.status === "released"
        ? "Receipt available for this released result."
        : "Minimum cohort not met; no count or receipt released.";
  } catch (err) {
    if (run !== revision) return;
    $("query-count").textContent = "—";
    $("query-state").textContent = "Query refused";
    notice(err.message);
  }
});
async function check(kind) {
  let out = $(kind + "-result");
  out.textContent = "Testing…";
  out.className = "";
  try {
    let r = await fetch("/api/cohort", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(
        kind === "selector"
          ? { diagnosis_code: "44054006", patient_id: "TEST-SELECTOR" }
          : { diagnosis_code: "999999999999999999" },
      ),
    });
    let body = await r.json();
    let pass =
      kind === "selector"
        ? r.status === 422 && !JSON.stringify(body).includes("TEST-SELECTOR")
        : r.ok && body.status === "suppressed" && !("count" in body);
    out.textContent = pass ? "Passed" : "Unexpected response";
    out.className = pass ? "pass" : "fail";
  } catch {
    out.textContent = "Unavailable";
    out.className = "fail";
  }
}
$("attack-selector").addEventListener("click", () => check("selector"));
$("attack-small").addEventListener("click", () => check("small"));
$("download").addEventListener("click", () => {
  if (!latest) return;
  let blob = new Blob([JSON.stringify(latest, null, 2)], {
      type: "application/json",
    }),
    link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "clara-research-receipt.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
});

const paths = [
  "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  "M4 6a8 3 0 1 0 16 0a8 3 0 1 0-16 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0",
  "M8 12a4 4 0 1 0 0-8 4 4 0 1 0 0 8M1 21v-2c0-6 14-6 14 0v2M16 4q7 4 0 8M18 15q5 1 4 6",
  "M12 2l9 4v6q-1 7-9 10Q4 19 3 12V6z M8 12l3 3 5-6",
  "M5 2h10l4 4v16H5z M9 10h6M9 14h6M9 18h4",
  "M3 12l6 6L21 5",
  "M4 4l16 16M4 20L20 4",
  "M8 8h13v13H8zM16 5V3H3v13h2",
];
function icon(i) {
  let box = el("span", undefined, "icon");
  box.innerHTML =
    '<svg width="19" height="19" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="' +
    paths[i] +
    '"/></svg>';
  return box;
}
document.querySelectorAll("nav button").forEach((b, i) => b.prepend(icon(i)));
function drawQuality(report) {
  const tables = Object.entries(report.tables);
  const sum = (k) => tables.reduce((n, [, s]) => n + s[k], 0);
  [
    ["Source rows", "input", 1],
    ["Accepted", "accepted", 5],
    ["Rejected", "rejected", 6],
    ["Duplicates", "duplicate", 7],
  ].forEach(([title, key, i]) => {
    let tile = el("div", undefined, "metric"),
      head = el("div", title);
    head.prepend(icon(i));
    const sub =
      key === "input"
        ? "Across " + tables.length + " files"
        : sum("input")
          ? ((100 * sum(key)) / sum("input")).toFixed(2) + "% of source rows"
          : "No source rows";
    tile.append(head, el("strong", format(sum(key))), el("span", sub, "sub"));
    $("metrics").append(tile);
  });
  for (let [name, t] of tables) {
    tableRow("files", [
      name + ".csv",
      format(t.input),
      format(t.accepted),
      t.input ? ((100 * t.accepted) / t.input).toFixed(2) + "%" : "—",
    ]);
    let td = $("files").lastChild.lastChild,
      bar = el("progress");
    bar.max = t.input || 1;
    bar.value = t.accepted;
    td.prepend(bar);
    tableRow("quality-rows", [
      labels[name],
      ...[t.input, t.accepted, t.rejected, t.duplicate].map(format),
    ]);
    for (let [r, n] of Object.entries(t.reasons)) {
      let [a, reason] = r.split(":");
      tableRow("rules", [
        labels[name],
        reason.replaceAll("_", " "),
        a,
        format(n),
      ]);
    }
  }
  $("runtime").textContent = "Built in " + report.elapsed_seconds + " s";
  for (let [name, ok] of Object.entries(report.checks))
    $("checks").append(
      el("div", (ok ? "✓  " : "×  ") + name.replaceAll("_", " "), "check-chip"),
    );
}
let dataset = {},
  domain = "observations";
function plot() {
  const entries = Object.entries(dataset[domain] || {}),
    root = $("plot");
  root.replaceChildren();
  $("legend").textContent = "";
  for (let b of $("series").children)
    b.classList.toggle("selected", b.value === domain);
  if (!entries.length) {
    root.textContent = "No annual totals eligible for release.";
    return;
  }
  let end = Number(entries.at(-1)[0]),
    years = Array.from(
      { length: Number($("period").value) },
      (_, i) => end - Number($("period").value) + 1 + i,
    );
  let max = Math.max(...years.map((y) => dataset[domain][y] || 0)),
    step = Math.pow(10, Math.floor(Math.log10(max / 4))),
    top = 4 * step * Math.ceil(max / (4 * step));
  const canvas = el("canvas"),
    w = root.clientWidth,
    h = 198,
    l = 42,
    r = w - 19,
    b = 168;
  canvas.width = w * 2;
  canvas.height = h * 2;
  canvas.style.width = "100%";
  canvas.setAttribute("role", "img");
  canvas.setAttribute(
    "aria-label",
    "Annual " + domain + " event totals. Select a year below for exact values.",
  );
  root.append(canvas);
  let c = canvas.getContext("2d");
  c.scale(2, 2);
  let dx = (r - l) / (years.length - 1);
  function draw(index) {
    c.clearRect(0, 0, w, h);
    c.font = "11px Arial";
    c.fillStyle = "#a2a5b9";
    c.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
      let y = b - 38 * i;
      c.fillText(
        Intl.NumberFormat("en", { notation: "compact" }).format((top * i) / 4),
        l - 9,
        y + 4,
      );
      c.strokeStyle = "#2b2d39";
      c.beginPath();
      c.moveTo(l, y);
      c.lineTo(r, y);
      c.stroke();
    }
    c.textAlign = "center";
    let grad = c.createLinearGradient(0, 10, 0, b);
    grad.addColorStop(0, "#828bff65");
    grad.addColorStop(1, "#828bff03");
    years.forEach((year, i) => {
      let x = l + dx * i,
        n = dataset[domain][year],
        prev = dataset[domain][year - 1];
      c.fillStyle = "#a2a5b9";
      if ((years.length - 1 - i) % Math.ceil(54 / dx) === 0)
        c.fillText(year, x, 189);
      if (!n) return;
      let y = b - (n / top) * 152;
      if (i && prev) {
        let py = b - (prev / top) * 152;
        c.beginPath();
        c.moveTo(x - dx, py);
        c.lineTo(x, y);
        c.strokeStyle = "#969fff";
        c.lineWidth = 2.5;
        c.stroke();
        c.lineWidth = 1;
        c.lineTo(x, b);
        c.lineTo(x - dx, b);
        c.closePath();
        c.fillStyle = grad;
        c.fill();
      }
      if (i === index || (!prev && !dataset[domain][year + 1])) {
        c.beginPath();
        c.arc(x, y, 4, 0, 7);
        c.fillStyle = "#c7caff";
        c.fill();
      }
    });
    let year = years[index],
      n = dataset[domain][year];
    output.textContent = n ? format(n) + " " + domain : "No released total";
    select.value = year;
  }
  let select = el("select"),
    output = el("b");
  select.setAttribute("aria-label", "Activity year");
  years.forEach((y) => select.add(new Option(y, y)));
  $("legend").append(select, output);
  select.onchange = () => draw(years.indexOf(+select.value));
  canvas.onpointermove = (e) =>
    draw(
      Math.max(0, Math.min(years.length - 1, Math.round((e.offsetX - l) / dx))),
    );
  draw(years.length - 1);
}
async function charts() {
  try {
    dataset = await json("/api/activity");
  } catch {
    $("plot").textContent = "Activity unavailable";
    return;
  }
  for (let name of Object.keys(dataset)) {
    let btn = el("button", labels[name]);
    btn.value = name;
    btn.onclick = () => {
      domain = name;
      plot();
    };
    $("series").append(btn);
  }
  $("period").onchange = plot;
  new ResizeObserver(() => {
    if ($("plot").clientWidth) plot();
  }).observe($("plot"));
  plot();
}
function wave() {
  const canvas = $("wave"),
    c = canvas.getContext("2d");
  canvas.width = 850;
  canvas.height = 800;
  for (let i = 0; i < 108; i++) {
    const y = i * 8 - 20,
      a = i * 0.105,
      center = 785 - 0.2 * y,
      offset = 115 * Math.sin(a);
    const x1 = center + offset,
      x2 = center - offset;
    if (i % 3 === 0) {
      c.strokeStyle = "#acaeff42";
      c.lineWidth = 2;
      c.beginPath();
      c.moveTo(x1, y);
      c.lineTo(x2, y + 25);
      c.stroke();
    }
    for (const [x, z, d] of [
      [x1, y, Math.cos(a)],
      [x2, y + 25, -Math.cos(a)],
    ]) {
      c.beginPath();
      c.arc(x, z, 4 + d, 0, 2 * Math.PI);
      c.fillStyle = "rgba(185,192,255," + (0.5 + 0.27 * d) + ")";
      c.fill();
    }
  }
}
const form = $("query-form");
let revision = 0;
function sync() {
  const f = form.elements;
  f.min_age_at_first_drug.disabled = !f.drug.value;
  f.lab_value.disabled = f.lab_comparator.disabled = !f.lab_code.value;
  f.lab_after_first_drug.disabled = !f.lab_code.value || !f.drug.value;
}
form.oninput = () => {
  revision++;
  $("criteria").textContent = "";
  sync();
  $("query-count").textContent = "—";
  $("query-state").textContent = "Run to update result";
  $("query-detail").textContent = "";
};
function resetOfficial() {
  revision++;
  if (officialCriteria) $("criteria").textContent = describe(officialCriteria);
  if (officialResult) keepReceipt(officialResult);
  applyOfficial();
  sync();
  $("query-count").textContent = $("official-count").textContent;
  $("query-state").textContent = $("official-state").textContent;
  $("query-detail").textContent = "Official research question";
}
$("open-official").onclick = $("reset").onclick = resetOfficial;
$("test-all").onclick = async () => {
  await Promise.all([check("selector"), check("small")]);
};
openPage("overview");
wave();
init().then(() => {
  if (!form.querySelector(".actions").hidden) sync();
  charts();
});

function configureDemo(examples) {
  $("connection").textContent = "Synthetic demo · Saved results";
  const picker = el("select");
  const label = el("label", "Choose a saved query");
  label.append(picker);
  const hint = el(
    "p",
    "These examples use precomputed aggregates. Run CLARA locally for custom queries.",
  );
  form.before(label, hint);
  const controls = form.querySelectorAll("input,select");
  examples.forEach((example, index) =>
    picker.add(new Option(example.label, index)),
  );
  function choose() {
    const q = examples[picker.selectedIndex].query;
    for (const control of controls) {
      if (control.type === "checkbox")
        control.checked = Boolean(q[control.name]);
      else control.value = q[control.name] ?? "";
      control.disabled = true;
    }
    $("criteria").textContent = describe(q);
    $("query-count").textContent = "—";
    $("query-state").textContent = "Loading…";
    $("query-detail").textContent = "";
    const current = ++revision;
    post(q)
      .then((result) => {
        if (current !== revision) return;
        showResult(result, "query-count", "query-state");
        $("query-detail").textContent =
          result.status === "released"
            ? "Saved aggregate from the synthetic dataset."
            : result.message;
      })
      .catch((error) => notice(error.message));
  }
  picker.onchange = choose;
  form.querySelector(".actions").hidden = true;
  form.onsubmit = (e) => e.preventDefault();
  $("open-official").onclick = () => {
    picker.selectedIndex = 0;
    choose();
  };
  $("privacy").querySelector("article > p").textContent =
    "The demo checks its query allowlist and a saved suppression response. The local test suite exercises the database rules.";
  $("cohort").querySelector("article > p").textContent =
    "Review the filters behind each result.";
  choose();
}
