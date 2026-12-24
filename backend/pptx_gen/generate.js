/* PowerPoint generator (pptxgenjs).  Usage: node generate.js <input.json> <output.pptx>
 * Input JSON: { model: {...slide-ready data...}, images: { name: <base64 png> } } */
const fs = require("fs");
const PptxGenJS = require("pptxgenjs");

const [, , inPath, outPath] = process.argv;
const { model, images } = JSON.parse(fs.readFileSync(inPath, "utf8"));
const img = (k) => (images[k] ? "image/png;base64," + images[k] : null);

const NAVY = "0F2A4A", BLUE = "0F62FE", GREY = "6F7782", LIGHT = "F2F4F8", WHITE = "FFFFFF";
const SEV = { critical: "DA1E28", high: "FF832B", medium: "D2A106", low: "24A148", info: "0F62FE", "compliant": "24A148", "below recommendation": "B88400", "below ibm minimum": "DA1E28",
  healthy: "24A148", warning: "B88400", "not assessed": "6F7782" };
const pptx = new PptxGenJS();
pptx.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pptx.title = model.title;
pptx.author = model.consultant || "IBM Security";

pptx.defineSlideMaster({
  title: "BODY", background: { color: WHITE },
  objects: [
    { rect: { x: 0, y: 0, w: 13.33, h: 0.9, fill: { color: NAVY } } },
    { rect: { x: 0, y: 0.9, w: 13.33, h: 0.05, fill: { color: BLUE } } },
    { text: { text: `${model.customer}  |  ${model.classification}`, options: { x: 0.4, y: 7.05, w: 8, h: 0.3, fontSize: 9, color: GREY } } },
  ],
  slideNumber: { x: 12.4, y: 7.05, fontSize: 9, color: GREY },
});

pptx.defineSlideMaster({ title: "LEGAL", background: { color: WHITE }, slideNumber: { x: 12.3, y: 7.0, w: 0.6, h: 0.3, fontSize: 11, color: "161616", align: "right" } });

function slide(title, notes) {
  const s = pptx.addSlide({ masterName: "BODY" });
  s.addText(title, { x: 0.4, y: 0.12, w: 12.5, h: 0.65, fontSize: 24, bold: true, color: WHITE, fontFace: "Calibri" });
  if (notes) s.addNotes(notes);
  return s;
}
function commentBox(s, text, y = 6.35) {
  if (!text) return;
  s.addShape(pptx.ShapeType.rect, { x: 0.4, y, w: 12.5, h: 0.6, fill: { color: "FFF8E1" }, line: { color: "F1C21B", width: 0.75 } });
  s.addText("Consultant comment: " + text, { x: 0.5, y, w: 12.3, h: 0.6, fontSize: 10, color: "5B4A00", valign: "middle", fit: "shrink" });
}
function kpi(s, x, y, w, label, value, color = NAVY) {
  s.addShape(pptx.ShapeType.rect, { x, y, w, h: 1.1, fill: { color: LIGHT }, line: { color: "DDE1E6", width: 0.5 } });
  s.addText(String(value), { x, y: y + 0.08, w, h: 0.65, align: "center", fontSize: 28, bold: true, color });
  s.addText(label, { x, y: y + 0.72, w, h: 0.32, align: "center", fontSize: 10, color: GREY });
}
function table(s, header, rows, opts) {
  const hdr = header.map((h) => ({ text: h, options: { bold: true, color: WHITE, fill: { color: NAVY }, fontSize: opts.fontSize || 10 } }));
  const body = rows.map((r, i) => r.map((c) => {
    const txt = String(c ?? "");
    const sevColor = SEV[txt.toLowerCase()];
    return { text: txt, options: { fontSize: opts.fontSize || 10, fill: { color: i % 2 ? LIGHT : WHITE }, color: sevColor || "1F2328", bold: !!sevColor } };
  }));
  s.addTable([hdr, ...body], { x: opts.x ?? 0.4, y: opts.y ?? 1.2, w: opts.w ?? 12.5, colW: opts.colW, rowH: opts.rowH, border: { type: "solid", color: "DDE1E6", pt: 0.5 }, valign: "middle", margin: 0.05, autoPage: false });
}
const sec = (k) => model.sections.includes(k);
const cm = (k) => model.comments["section:" + k];
const ov = model.overall || {};

/* 1 Cover */
{
  const s = pptx.addSlide();
  s.background = { color: NAVY };
  s.addShape(pptx.ShapeType.rect, { x: 0, y: 4.9, w: 13.33, h: 0.08, fill: { color: BLUE } });
  if (model.logo) s.addImage({ data: model.logo, x: 0.7, y: 0.5, w: 2.2, h: 1.0, sizing: { type: "contain", w: 2.2, h: 1.0 } });
  s.addText(model.title, { x: 0.7, y: 2.0, w: 12, h: 1.1, fontSize: 40, bold: true, color: WHITE });
  s.addText(model.customer, { x: 0.7, y: 3.2, w: 12, h: 0.6, fontSize: 24, color: "C6D4F0" });
  s.addText(`Overall health score ${ov.score ?? "n/a"}/100  |  Risk: ${ov.risk_level ?? "n/a"}`, { x: 0.7, y: 4.1, w: 12, h: 0.5, fontSize: 18, color: WHITE, bold: true });
  s.addText(`Prepared by ${model.consultant || "IBM Security"}  -  ${model.generated}  -  QRadar ${model.version || ""}`, { x: 0.7, y: 5.3, w: 12, h: 0.4, fontSize: 14, color: "C6D4F0" });
  s.addText(model.classification.toUpperCase(), { x: 0.7, y: 6.6, w: 6, h: 0.3, fontSize: 11, color: "C6D4F0" });
}

/* 1a Legal Notes and Disclaimer: dedicated white slide directly after the cover (text comes from the shared legal template) */
if (model.legal && model.legal.paragraphs) {
  const L = model.legal;
  const s = pptx.addSlide({ masterName: "LEGAL" });
  s.addText(L.title.charAt(0).toUpperCase() + L.title.slice(1), { x: 0.7, y: 0.7, w: 4.4, h: 1.9, fontSize: 36, fontFace: "Calibri", color: "161616", valign: "top", margin: 0 });
  // font size is chosen from the amount of text so the five paragraphs always fit on one slide without shrinking below a readable size
  const chars = L.paragraphs.reduce((n, t) => n + t.length, 0);
  const fs = chars > 1700 ? 11 : 12;
  s.addText(L.paragraphs.map((t, i) => ({ text: t, options: { breakLine: i < L.paragraphs.length - 1, paraSpaceAfter: 9 } })),
    { x: 5.6, y: 0.75, w: 7.1, h: 5.9, fontSize: fs, fontFace: "Calibri", color: "161616", valign: "top", align: "left", margin: 0, lineSpacingMultiple: 1.1 });
}

/* 1b Critical findings (P0): every Critical + High item, ranked, 10 per slide - always present, directly after the cover; never truncated */
{
  const cf = model.critical_findings || [];
  const PER = 10, pages = Math.max(1, Math.ceil(cf.length / PER));
  for (let pg = 0; pg < pages; pg++) {
    const s = slide(pages > 1 ? `Critical Findings (${pg + 1} of ${pages})` : "Critical Findings");
    if (cf.length) {
      s.addText(model.critical_counts, { x: 0.4, y: 1.05, w: 12.5, h: 0.4, fontSize: 14, bold: true, color: BLUE });
      table(s, ["#", "Risk", "Finding", "Module", "Recommended action"], cf.slice(pg * PER, (pg + 1) * PER).map((c) => [c.rank, c.indicator, c.title, c.modules, c.action]),
        { x: 0.4, y: 1.5, w: 12.5, fontSize: 9, colW: [0.4, 0.9, 3.6, 2.2, 5.4] });
    } else {
      s.addText("No critical or high-risk findings were identified.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
    }
  }
}

/* 2 Executive summary */
if (sec("executive_summary")) {
  const s = slide("Executive Summary");
  if (img("gauge")) s.addImage({ data: img("gauge"), x: 0.5, y: 1.2, w: 3.6, h: 2.2 });
  if (img("donut")) s.addImage({ data: img("donut"), x: 0.7, y: 3.6, w: 3.2, h: 2.7 });
  s.addText(model.summary.headline, { x: 4.4, y: 1.15, w: 8.5, h: 0.5, fontSize: 18, bold: true, color: BLUE });
  s.addText(model.summary.paragraphs.map((t) => ({ text: t, options: { breakLine: true, paraSpaceAfter: 8 } })), { x: 4.4, y: 1.7, w: 8.5, h: 3.4, fontSize: 12, color: "1F2328", valign: "top", fit: "shrink" });
  const cl = (model.summary.critical_findings || []).slice(0, 3).map((t) => ({ text: t, options: { bullet: true, breakLine: true, color: "DA1E28", bold: true } }));
  const hl = model.summary.highlights.slice(0, cl.length ? 2 : 4).map((t) => ({ text: t, options: { bullet: true, breakLine: true } }));
  if (cl.length) s.addText("Critical Findings Requiring Attention", { x: 4.4, y: 4.75, w: 8.5, h: 0.3, fontSize: 12, bold: true, color: "DA1E28" });
  if (cl.length || hl.length) s.addText([...cl, ...hl], { x: 4.4, y: cl.length ? 5.05 : 5.1, w: 8.5, h: cl.length ? 1.3 : 1.2, fontSize: 10, color: GREY, valign: "top", fit: "shrink" });
  commentBox(s, cm("executive_summary"));
}

/* 3 Environment */
if (sec("environment")) {
  const s = slide("Environment Overview");
  const e = model.environment;
  kpi(s, 0.4, 1.2, 2.9, "QRadar version", e.version);
  kpi(s, 3.5, 1.2, 2.9, "Deployment type", e.deployment_type);
  kpi(s, 6.6, 1.2, 2.9, "Hosts", e.hosts);
  kpi(s, 9.7, 1.2, 3.2, "Install type", e.install_type);
  const why = {};                                          // a long "value (reason)" is split: the table keeps the value, the note below keeps the reason
  const envRows = e.rows.filter((r) => ["Fix pack", "Build", "Operating system", "Appliance model", "Platform", "Hypervisor", "Virtualization technology", "Hardware type", "CPU architecture", "Console count", "Managed hosts"].includes(r[0]))
    .map((r) => { const m = /^(.*?) \((.{40,})\)$/.exec(String(r[1])); if (m) { why[r[0]] = m[2]; return [r[0], m[1]]; } return r; });
  table(s, ["Field", "Validated value"], envRows, { x: 0.4, y: 2.55, w: 6.2, fontSize: 9, colW: [2.2, 4.0], rowH: 0.24 });
  const V = e.virt || [];
  if (V.length > 1) table(s, ["Host", "Platform", "Hypervisor", "Virtualization", "Hardware Type"], V.slice(0, 7).map((r) => [r[0], r[2], r[3], r[4], r[5]]), { x: 6.8, y: 2.6, w: 6.1, fontSize: 8, colW: [1.3, 1.1, 1.1, 1.4, 1.2] });
  else table(s, ["Hostname", "Role", "CPU", "RAM", "Disk"], model.nodes.slice(0, 8).map((n) => [n.hostname, n.role, n.cpu ?? "-", n.ram, n.disk]), { x: 6.8, y: 2.6, w: 6.1, fontSize: 9, colW: [2.2, 1.1, 0.7, 1.0, 1.1] });
  const vnote = (e.virt_note ? "  " + e.virt_note : "") + Object.entries(why).map(([k, v]) => `  ${k}: ${v}.`).join("");
  s.addText("Only values validated against a bundle file are shown; anything else reads 'Unable To Validate'." + vnote, { x: 0.4, y: 5.55, w: 12.5, h: 0.6, fontSize: 9, color: GREY, valign: "top", fit: "shrink" });
  commentBox(s, cm("environment"));
}

/* 4 Deployment - slide 1: the architecture alone (fits one slide, sized from the real image ratio); slide 2: facts and tables */
if (sec("deployment")) {
  const d = model.deployment;
  const s = slide("Deployment Architecture");
  const boxW = 12.5, boxH = 5.25;                         // free area between the title bar and the footer
  let w = boxW, h = w / d.image_ratio;
  if (h > boxH) { h = boxH; w = h * d.image_ratio; }
  s.addImage({ data: img("deployment"), x: 0.4 + (boxW - w) / 2, y: 1.1 + (boxH - h) / 2, w, h });
  s.addText(d.arch_summary.join("   |   "), { x: 0.4, y: 6.45, w: 12.5, h: 0.5, fontSize: 10, color: GREY, valign: "middle", fit: "shrink" });

  const s2 = slide("Deployment Summary");
  table(s2, ["Environment Summary", "Count"], d.summary, { x: 0.4, y: 1.2, w: 5.2, fontSize: 9, colW: [3.5, 1.7], rowH: 0.25 });
  s2.addText([{ text: "Architecture", options: { bold: true, color: BLUE, breakLine: true } }].concat(d.arch_summary.map((t) => ({ text: t, options: { bullet: true, breakLine: true } }))),
    { x: 5.9, y: 1.15, w: 3.0, h: 1.8, fontSize: 10, color: "1F2328", fit: "shrink", valign: "top" });
  const haRows = d.ha || [];
  const haLine = (k) => (haRows.find((r) => r[0] === k) || [])[1] || "";
  const notes = d.observations.filter((t) => !t.startsWith("Host connections") && !t.startsWith("Removed managed host") && !/High Availability/.test(t)).slice(0, 4)
    .map((t) => ({ text: t, options: { bullet: true, breakLine: true } }))
    .concat(d.recommendations.slice(0, 2).map((t) => ({ text: t, options: { bullet: true, breakLine: true, bold: true, color: BLUE } })));
  s2.addText(notes, { x: 9.1, y: 1.15, w: 3.8, h: 3.2, fontSize: 9, color: "1F2328", fit: "shrink", valign: "top" });
  if (haRows.length) {
    s2.addText([{ text: "High Availability Assessment", options: { bold: true, color: BLUE, breakLine: true } },
      { text: `Status: ${haLine("Status")}`, options: { bullet: true, breakLine: true } },
      { text: `Protected Hosts: ${haLine("Protected Hosts")}`, options: { bullet: true, breakLine: true } },
      { text: `Risk: ${haLine("Risk")}`, options: { bullet: true, breakLine: true } }],
      { x: 5.9, y: 3.0, w: 3.0, h: 1.25, fontSize: 9, color: "1F2328", fit: "shrink", valign: "top" });
  }
  const shown = d.hosts.slice(0, 6);
  const extra = d.hosts.length - shown.length;
  const n = d.host_header.length;
  const wm = { "Hostname": 1.9, "IP Address": 1.4, "Role": 1.6, "Version": 1.0, "Appliance Type": 1.4, "Platform": 1.5, "Hypervisor": 1.6, "HA Status": 1.7, "Health Status": 1.4 };
  const tot = d.host_header.reduce((a, c) => a + (wm[c] || 1.5), 0);
  const colW = d.host_header.map((c) => ((wm[c] || 1.5) / tot) * 12.5);
  table(s2, d.host_header, shown, { x: 0.4, y: 4.3, w: 12.5, fontSize: 9, colW, rowH: 0.25 });
  if (extra > 0) s2.addText(`+ ${extra} more host(s) - see the full report`, { x: 0.4, y: 6.08, w: 12.5, h: 0.25, fontSize: 9, color: GREY });
  commentBox(s2, cm("deployment"));
}

/* 5 Notifications */
if (sec("notifications")) {
  const s = slide("Notification Analysis");
  const b = model.notif.by_severity;
  ["critical", "high", "medium", "low"].forEach((k, i) => kpi(s, 0.4 + i * 3.15, 1.2, 3.0, k.toUpperCase(), b[k] || 0, SEV[k]));
  s.addText(`Total unique: ${model.notif.total}  |  Hidden duplicates: ${model.notif.hidden}`, { x: 0.4, y: 2.2, w: 12, h: 0.3, fontSize: 10, color: "57606A" });
  table(s, ["Notification", "Severity", "Occ.", "First seen", "Last seen", "Affected object", "Recommendation", "Status"],
    model.notif.top.slice(0, 7).map((n) => [n.notification.slice(0, 60), n.severity, String(n.occurrences), n.first_seen, n.last_seen, n.affected_object.slice(0, 36), n.recommendation.slice(0, 90), n.status]),
    { y: 2.55, fontSize: 8, colW: [2.4, 0.8, 0.5, 1.3, 1.3, 1.9, 3.4, 0.7] });
  commentBox(s, cm("notifications"));
}

/* 5b Offenses */
if (sec("offenses")) {
  const s = slide("Offense Analysis");
  const o = model.offenses || {};
  if (o.has_data) {
    kpi(s, 0.4, 1.2, 3.0, "Total", o.total || "n/a");
    kpi(s, 3.55, 1.2, 3.0, "Active", o.active || "n/a", "24A148");
    kpi(s, 6.7, 1.2, 3.0, "Inactive", o.inactive || "n/a");
    kpi(s, 9.85, 1.2, 3.0, "Dormant", o.dormant || "n/a", "FF832B");
    if (o.source) s.addText("Data source: " + o.source, { x: 0.4, y: 2.3, w: 12.5, h: 0.25, fontSize: 9, color: GREY });
    table(s, ["Metric", "Current Count", "IBM Limit", "Utilization", "Remaining", "Status"], o.matrix, { x: 0.4, y: 2.55, w: 6.2, fontSize: 9, colW: [1.7, 1.0, 1.0, 0.9, 0.8, 0.8] });
    if (o.recommendations && o.recommendations.length) {
      table(s, ["Level", "Title", "Recommendation"], o.recommendations, { x: 6.8, y: 2.55, w: 6.1, fontSize: 8, colW: [1.0, 1.8, 3.3] });
    } else {
      s.addText(o.intro || "Offense volume healthy. No offense threshold concerns detected.", { x: 6.8, y: 2.6, w: 6.1, h: 2.0, fontSize: 11, color: "1F2328" });
    }
    if (o.limits_note) s.addText(o.limits_note, { x: 0.4, y: 5.6, w: 12.5, h: 0.4, fontSize: 9, color: GREY });
  } else {
    s.addText("Offense counts are not included in a get_logs bundle. Counts can be entered manually from the QRadar Console or REST API.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
  }
  commentBox(s, cm("offenses"));
}

/* 6 Log sources */
if (sec("logsources")) {
  const s = slide("Log Source Analysis");
  const l = model.logsources;
  kpi(s, 0.4, 1.2, 2.0, "Total", l.total || 0); kpi(s, 2.5, 1.2, 2.0, "Healthy", l.healthy || 0, "24A148"); kpi(s, 4.6, 1.2, 2.0, "Warning", l.warning || 0, "FF832B");
  kpi(s, 6.7, 1.2, 2.0, "Critical", l.critical || 0, "DA1E28"); kpi(s, 8.8, 1.2, 2.0, "Not reporting", l.silent_count || 0, "FF832B");
  kpi(s, 10.9, 1.2, 2.0, "Health score", l.health_score == null ? "n/a" : l.health_score);
  if (img("protocols")) s.addImage({ data: img("protocols"), x: 0.4, y: 2.5, w: 4.8, h: 3.6, sizing: { type: "contain", w: 4.8, h: 3.6 } });
  const wcNote = sec("wincollect") && model.wincollect && model.wincollect.coverage !== "assessed";
  table(s, ["Top problematic source", "Protocol", "Issue", "Last event", "Recommendation"], (l.critical_rows || []).slice(0, wcNote ? 5 : 8),
    { x: 5.4, y: 2.55, w: 7.5, fontSize: 8, colW: [1.7, 1.0, 1.9, 0.9, 2.0] });
  if (wcNote) {   // limited WinCollect data: a compact note here, never an extra slide
    const w = model.wincollect;
    s.addShape(pptx.ShapeType.rect, { x: 5.4, y: 5.55, w: 7.5, h: 0.72, fill: { color: LIGHT }, line: { color: "DDE1E6", width: 0.5 } });
    s.addText([{ text: "WinCollect: " + w.coverage_label + " (score N/A). ", options: { bold: true } }, { text: w.narrative }],
      { x: 5.5, y: 5.55, w: 7.3, h: 0.72, fontSize: 8, color: NAVY, valign: "middle", fit: "shrink" });
  }
  commentBox(s, cm("logsources"));
}

/* 6b Event Coalescing & Storage Optimization */
if (sec("coalescing") && model.coalescing && model.coalescing.has_data) {
  const c = model.coalescing;
  const s = slide("Event Coalescing & Storage Optimization");
  c.kpis.forEach(([label, value], i) => kpi(s, 0.4 + i * 2.52, 1.1, 2.4, label, value, i === 3 && value > 0 ? "FF832B" : i === 4 && value > 0 ? "DA1E28" : NAVY));
  if (img("co_status")) s.addImage({ data: img("co_status"), x: 0.4, y: 2.45, w: 3.3, h: 2.8, sizing: { type: "contain", w: 3.3, h: 2.8 } });
  if (img("co_top")) { s.addText("Sources needing review (average EPS)", { x: 3.9, y: 2.4, w: 5.2, h: 0.3, fontSize: 11, bold: true, color: NAVY });
    s.addImage({ data: img("co_top"), x: 3.9, y: 2.7, w: 5.2, h: 2.55, sizing: { type: "contain", w: 5.2, h: 2.55 } }); }
  else s.addText("No log source with coalescing disabled needs review.", { x: 3.9, y: 2.7, w: 5.2, h: 0.6, fontSize: 12, color: GREY });
  s.addText("Top findings", { x: 9.3, y: 2.4, w: 3.6, h: 0.3, fontSize: 11, bold: true, color: NAVY });
  if (c.top.length) table(s, ["Log source", "EPS", "Risk"], c.top.map((r) => [r[0].slice(0, 26), r[2], r[3]]), { x: 9.3, y: 2.75, w: 3.6, fontSize: 8, colW: [2.0, 0.6, 1.0], rowH: 0.3 });
  if (c.total_review > c.top.length) s.addText(`+ ${c.total_review - c.top.length} more - see the next slides and the report`, { x: 9.3, y: 4.95, w: 3.6, h: 0.3, fontSize: 8, color: GREY });
  const recs = (c.recommendations || []).slice(0, 3);
  if (recs.length) { s.addText("Key recommendations", { x: 0.4, y: 5.3, w: 12.5, h: 0.28, fontSize: 11, bold: true, color: NAVY });
    s.addText(recs.map((t) => ({ text: t.length > 230 ? t.slice(0, t.lastIndexOf(" ", 227)) + "..." : t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 0.4, y: 5.58, w: 12.5, h: 1.15, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" }); }
  else if (c.narrative.length) s.addText(c.narrative[0], { x: 0.4, y: 5.4, w: 12.5, h: 0.9, fontSize: 10, color: "1F2328", valign: "top", fit: "shrink" });
  s.addText(c.evidence, { x: 0.4, y: 6.8, w: 11.8, h: 0.25, fontSize: 7, color: GREY, italic: true, fit: "shrink" });
  commentBox(s, cm("coalescing"), 6.1);
  /* every High / Critical finding gets its own row, 5 per slide: never silently omitted */
  const D = c.details || [], PER = 5, pages = Math.ceil(D.length / PER);
  for (let pg = 0; pg < pages; pg++) {
    const d = slide(pages > 1 ? `Event Coalescing - High-Risk Sources (${pg + 1} of ${pages})` : "Event Coalescing - High-Risk Sources");
    d.addText(`${D.length} high or critical event coalescing finding(s). Impact is conditional: the collected data holds no event repetition statistics.`, { x: 0.4, y: 1.05, w: 12.5, h: 0.4, fontSize: 12, bold: true, color: BLUE });
    table(d, ["Log source", "EPS", "Storage", "Risk", "Observation", "Recommendation"], D.slice(pg * PER, (pg + 1) * PER),
      { x: 0.4, y: 1.55, w: 12.5, fontSize: 9, colW: [2.1, 1.1, 1.2, 0.9, 3.6, 3.6] });
  }
}

/* 7 WinCollect */
if (sec("wincollect") && model.wincollect.coverage === "assessed") {
  const s = slide("WinCollect");
  const w = model.wincollect;
  if (w.total) {
    kpi(s, 0.4, 1.2, 2.0, "Agents", w.total); kpi(s, 2.5, 1.2, 2.0, "Managed", w.managed, "24A148"); kpi(s, 4.6, 1.2, 2.0, "Standalone", w.standalone);
    kpi(s, 6.7, 1.2, 2.0, "Disconnected", w.disconnected, "DA1E28"); kpi(s, 8.8, 1.2, 2.0, "Connected", w.connected || 0, "24A148"); kpi(s, 10.9, 1.2, 2.0, "Errors", w.error, "DA1E28");
    if (img("wc_versions")) s.addImage({ data: img("wc_versions"), x: 0.4, y: 2.5, w: 6.2, h: 3.6, sizing: { type: "contain", w: 6.2, h: 3.6 } });
    table(s, ["Agent", "Version", "Mode", "Status", "Last heartbeat", "Log sources"], w.agent_rows || [], { x: 6.8, y: 2.6, w: 6.1, fontSize: 8, colW: [1.5, 0.8, 1.0, 1.0, 1.1, 0.7] });
  }
  commentBox(s, cm("wincollect"));
}

/* 8 Applications */
if (sec("applications")) {
  const s = slide("Applications");
  const a = model.applications;
  if (a.total) {
    kpi(s, 0.4, 1.2, 2.4, "Total", a.total); kpi(s, 2.85, 1.2, 2.4, "Running", a.running, "24A148"); kpi(s, 5.3, 1.2, 2.4, "Stopped", a.stopped); kpi(s, 7.75, 1.2, 2.4, "Error", a.error, "DA1E28"); kpi(s, 10.2, 1.2, 2.4, "High Risk", a.high_risk || 0, "DA1E28");
    const sum = (model.app_summary || []).join("   |   ");
    if (sum) s.addText(sum, { x: 0.4, y: 2.05, w: 12.5, h: 0.4, fontSize: 10, color: GREY });
    table(s, ["Application", "App ID", "Version", "Status", "Host", "Memory", "Health"], model.app_rows.slice(0, 12), { y: 2.6, fontSize: 8.5, rowH: 0.28, colW: [3.3, 1.0, 1.2, 1.5, 2.4, 1.5, 1.6] });
    if (a.total > 12) s.addText(`Showing 12 of ${a.total} applications (unhealthy first). The complete list with App ID, version, host and memory is in the PDF and Word report.`, { x: 0.4, y: 6.85, w: 12.5, h: 0.3, fontSize: 9, color: GREY, italic: true });
  } else s.addText("No application data was present in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
  commentBox(s, cm("applications"));
}

/* 8a Application & Content Optimization Opportunities */
if (sec("applications") && model.app_reco && model.app_reco.has_data) {
  const R = model.app_reco, S = R.summary, G = R.groups;
  const s = slide(R.title);
  kpi(s, 0.4, 1.1, 2.4, "Already Installed", S.already_installed, "24A148"); kpi(s, 2.85, 1.1, 2.4, "Needs Attention", S.needs_attention, S.needs_attention ? "DA1E28" : NAVY);
  kpi(s, 5.3, 1.1, 2.4, "Recommended", S.recommended, BLUE); kpi(s, 7.75, 1.1, 2.4, "Optional", S.optional); kpi(s, 10.2, 1.1, 2.4, "Compatibility Review", S.compatibility_review, "B88400");
  const col = (x, label, names, color) => {
    s.addText(label, { x, y: 2.35, w: 3.05, h: 0.3, fontSize: 12, bold: true, color });
    s.addText(names.length ? names.map((n) => ({ text: n, options: { bullet: true, breakLine: true } })) : [{ text: "None", options: { color: GREY } }], { x, y: 2.65, w: 3.05, h: 2.3, fontSize: 10.5, color: "1F2328", valign: "top", fit: "shrink" });
  };
  col(0.4, "Already Installed", G.installed, "24A148"); col(3.55, "Needs Attention", G.attention, "DA1E28"); col(6.7, "Recommended", G.recommended.concat(G.review), BLUE); col(9.85, "Optional", G.optional, GREY);
  const note = [R.na_line, R.inventory].filter(Boolean).join("   |   ");
  if (note) s.addText(note, { x: 0.4, y: 5.1, w: 12.5, h: 0.7, fontSize: 10, color: GREY, valign: "top", fit: "shrink" });
  s.addText("Already-installed items are not re-recommended; an unhealthy installed app is a fix, not an installation.", { x: 0.4, y: 6.6, w: 12.5, h: 0.3, fontSize: 9, color: GREY, italic: true });
  if (R.rows.length) {
    const t = slide(R.title + " - Actions");
    table(t, ["Application", "Current Status", "Recommendation", "Priority", "Business Benefit"], R.rows.slice(0, 9), { y: 1.2, fontSize: 9, colW: [2.2, 2.0, 4.6, 0.9, 2.8] });
    if (R.rows.length > 9) t.addText(`Showing 9 of ${R.rows.length} items; the complete list is in the PDF and Word report.`, { x: 0.4, y: 6.75, w: 12.5, h: 0.3, fontSize: 9, color: GREY, italic: true });
  }
  R.detail.slice(0, 6).forEach((d) => {
    const t = slide(`${d.name} - ${d.status}`);
    const rows = [["Observation", d.observation], ["Why it matters", d.why], ["Recommendation", d.recommendation], ["Priority", d.priority], ["Catalog link", d.link || "No verified catalog link"]];
    rows.forEach(([k, v], i) => {
      t.addText(k, { x: 0.5, y: 1.1 + i * 1.1, w: 2.3, h: 0.95, fontSize: 12, bold: true, color: NAVY, valign: "top" });
      t.addText(String(v), { x: 2.9, y: 1.1 + i * 1.1, w: 10, h: 0.95, fontSize: 12, color: "1F2328", valign: "top", fit: "shrink" });
    });
  });
}

/* 8b Reference Set Assessment */
if (sec("referencesets")) {
  const s = slide("Reference Set Assessment");
  const R = model.referencesets || {};
  if (R.has_data) {
    R.kpis.forEach(([label, value], i) => kpi(s, 0.4 + i * 3.15, 1.1, 3.0, label, value, i === 0 ? NAVY : value > 0 ? "DA1E28" : "24A148"));
    if (img("refset_chart")) s.addImage({ data: img("refset_chart"), x: 0.4, y: 2.3, w: 6.0, h: 2.9, sizing: { type: "contain", w: 6.0, h: 2.9 } });
    s.addText("Top 5 largest", { x: 6.6, y: 2.25, w: 6.3, h: 0.3, fontSize: 12, bold: true, color: NAVY });
    table(s, ["Reference Set", "Entries", "TTL", "Risk", "Status"], R.top5, { x: 6.6, y: 2.6, w: 6.3, fontSize: 8.5, rowH: 0.28, colW: [2.5, 0.8, 1.0, 0.8, 1.2] });
    s.addText(R.summary.slice(0, 4).map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 6.6, y: 4.5, w: 6.3, h: 0.7, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" });
    s.addText("Key findings", { x: 0.4, y: 5.25, w: 6.0, h: 0.28, fontSize: 11, bold: true, color: NAVY });
    s.addText((R.attention.length ? R.attention : []).concat(R.findings).slice(0, 3).map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 0.4, y: 5.5, w: 6.1, h: 1.5, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" });
    s.addText("Recommendations", { x: 6.6, y: 5.25, w: 6.3, h: 0.28, fontSize: 11, bold: true, color: NAVY });
    s.addText(R.recommendations.slice(0, 3).map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 6.6, y: 5.5, w: 6.3, h: 1.5, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" });
  } else s.addText("No reference set data was present in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
  commentBox(s, cm("referencesets"), 6.75);
}

/* 8c PSQL Database Health */
if (sec("dbstats")) {
  const s = slide("PSQL Database Health");
  const D = model.dbstats || {};
  if (D.has_data) {
    D.kpis.forEach(([label, value], i) => kpi(s, 0.4 + i * 3.15, 1.1, 3.0, label, value, i === 2 && value > 0 ? "DA1E28" : NAVY));
    if (img("db_largest")) s.addImage({ data: img("db_largest"), x: 0.4, y: 2.3, w: 6.1, h: 2.5, sizing: { type: "contain", w: 6.1, h: 2.5 } });
    if (img("db_bloat")) s.addImage({ data: img("db_bloat"), x: 6.8, y: 2.3, w: 6.1, h: 2.5, sizing: { type: "contain", w: 6.1, h: 2.5 } });
    s.addText("Analysis", { x: 0.4, y: 4.85, w: 6.1, h: 0.28, fontSize: 11, bold: true, color: NAVY });
    s.addText(D.summary.map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 0.4, y: 5.12, w: 6.1, h: 1.7, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" });
    s.addText("Recommendations (not executed)", { x: 6.8, y: 4.85, w: 6.1, h: 0.28, fontSize: 11, bold: true, color: NAVY });
    s.addText(D.recommendations.concat(D.actions).map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 2 } })), { x: 6.8, y: 5.12, w: 6.1, h: 1.7, fontSize: 9, color: "1F2328", valign: "top", fit: "shrink" });
  } else s.addText("No PostgreSQL statistics (q_db_size, q_table_size, q_table_bloat) were present in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
  commentBox(s, cm("dbstats"), 6.75);
}

/* 9 Performance: charts are only drawn when their samples exist - never an empty placeholder */
if (sec("performance")) {
  const P = model.perf || {};
  const place = (s, keys, y) => {
    const have = keys.filter((k) => img(k));
    have.forEach((k, i) => {
      const w = have.length === 1 ? 12.5 : 6.1;
      s.addImage({ data: img(k), x: 0.4 + i * 6.4, y, w, h: 2.5, sizing: { type: "contain", w, h: 2.5 } });
    });
    return have.length;
  };
  const note = (s, text, y) => s.addText(text, { x: 0.5, y, w: 12.3, h: 0.5, fontSize: 12, color: GREY, fit: "shrink" });

  const a = slide("Performance" + (P.host ? " - " + P.host : ""));
  a.addText(P.verdict || "", { x: 0.4, y: 1.05, w: 12.5, h: 0.5, fontSize: 12, bold: true, color: NAVY, fit: "shrink" });
  const n1 = place(a, ["perf_cpu", "perf_mem"], 1.6);
  let y1 = n1 ? 4.2 : 1.7;
  if ((P.stats || []).length) table(a, ["Metric", "Average", "p95", "Peak", "Samples", "Source"], P.stats.slice(0, 6), { y: y1, fontSize: 9, colW: [2.6, 2.4, 1.2, 2.6, 1.2, 2.5] });
  else if (!P.host) note(a, "Required source data not found in the collected bundle.", y1);
  commentBox(a, cm("performance"));

  if (P.host && (img("perf_disk") || img("perf_net") || img("perf_load") || (P.disks || []).length)) {
    const b = slide("Performance - Disk, Network and Load" + " - " + P.host);
    const n2 = place(b, ["perf_disk", "perf_net"], 1.15);
    const n3 = n2 ? 0 : place(b, ["perf_load"], 1.15);
    const yb = n2 || n3 ? 3.8 : 1.3;
    if ((P.disks || []).length) table(b, ["Mount", "Size", "Used", "Free", "Use %", "Level"], P.disks.slice(0, 7), { y: yb, fontSize: 9, colW: [4.0, 2.0, 2.0, 2.0, 1.2, 1.3] });
    (P.notes || []).filter((t) => !t.startsWith("CPU") && !t.startsWith("Memory")).slice(0, 2).forEach((t, i) => note(b, t, 6.0 + i * 0.3));
  }

  const c = slide("Performance - Top Processes and Findings");
  if ((P.procs || []).length) {
    c.addText("Top 10 CPU processes", { x: 0.4, y: 1.05, w: 6, h: 0.3, fontSize: 12, bold: true, color: NAVY });
    table(c, ["#", "Process", "PID", "CPU %", "MEM %"], P.procs.slice(0, 10), { y: 1.4, w: 5.6, fontSize: 9, colW: [0.4, 2.4, 0.9, 0.95, 0.95] });
  } else note(c, "Process data (top / ps / pidstat) was not found in the collected bundle.", 1.2);
  const rows = (model.perf_rows || []).slice(0, 6);
  if (rows.length) table(c, ["Host", "Metric", "Severity", "Finding"], rows, { x: 6.2, y: 1.4, w: 6.7, fontSize: 9, colW: [1.1, 1.4, 0.9, 3.3] });
  else c.addText(P.verdict || "", { x: 6.2, y: 1.4, w: 6.7, h: 1.2, fontSize: 12, color: "1F2328", valign: "top", fit: "shrink" });
  if ((P.recos || []).length) c.addText(P.recos.map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 4 } })), { x: 6.2, y: 4.1, w: 6.7, h: 2.2, fontSize: 10, color: "1F2328", valign: "top", fit: "shrink" });
}

/* 9b Infrastructure assessment (IBM sizing) */
if (sec("sizing")) {
  const s = slide("Infrastructure Assessment");
  const Z = model.sizing || {};
  if (Z.has_data) {
    s.addText(Z.intro, { x: 0.4, y: 1.05, w: 12.5, h: 0.5, fontSize: 10, color: GREY, valign: "top", fit: "shrink" });
    table(s, ["Host", "Role", "CPU", "IBM CPU", "RAM (GB)", "IBM RAM", "Storage", "Status"], Z.matrix, { y: 1.6, fontSize: 9, colW: [1.3, 1.6, 0.7, 1.4, 1.0, 1.8, 1.9, 2.8] });
    const y2 = 1.6 + 0.32 * (Z.matrix.length + 1) + 0.25;
    s.addText([...Z.summary.map((r) => [r[0], r[1]]), ["Platform", (Z.platform_line || "").replace(/^Platform: /, "")], ["Virtualization / Hardware Type", Z.hardware_line || ""]].map((r) => ({ text: `${r[0]}: ${r[1]}`, options: { bullet: true, breakLine: true } })), { x: 0.4, y: y2, w: 12.5, h: Math.max(1.2, 6.3 - y2), fontSize: 10, color: "1F2328", valign: "top", fit: "shrink" });
    commentBox(s, cm("sizing"));
    const f = slide("Infrastructure Findings and Recommendations");
    if (Z.non_compliant.length) {
      table(f, ["Host", "Metric", "Severity", "Observation", "Impact", "Recommendation"], Z.findings, { y: 1.15, fontSize: 8, colW: [0.9, 0.9, 0.8, 3.7, 2.9, 3.3] });
      if (Z.correlations.length) f.addText(Z.correlations.map((t) => ({ text: t, options: { bullet: true, breakLine: true } })), { x: 0.4, y: 5.5, w: 12.5, h: 0.8, fontSize: 9, bold: true, color: "DA1E28", valign: "top", fit: "shrink" });
    } else f.addText("All assessed hosts meet the IBM recommended CPU, memory and storage allocations.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
    if (Z.notes.length) f.addText(Z.notes.join("  "), { x: 0.4, y: 6.4, w: 12.5, h: 0.55, fontSize: 8, color: GREY, valign: "top", fit: "shrink" });
  } else s.addText("Infrastructure sizing could not be validated: the QRadar version or the host hardware inventory was not present in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.8, fontSize: 16, color: GREY });
}

/* 9b2 EPS and infrastructure capacity */
if (sec("capacity")) {
  const K = model.capacity || {};
  const s = slide("EPS Capacity Assessment");
  if (K.has_data) {
    K.kpi.forEach((k, i) => kpi(s, 0.4 + i * 2.1, 1.1, 2.0, k[0], k[1], i === 5 ? "DA1E28" : NAVY));
    s.addText(K.summary, { x: 0.4, y: 2.3, w: 12.5, h: 0.5, fontSize: 10, color: GREY, valign: "top", fit: "shrink" });
    if (img("cap_gauge")) s.addImage({ data: img("cap_gauge"), x: 0.4, y: 2.9, w: 2.6, h: 1.7, sizing: { type: "contain", w: 2.6, h: 1.7 } });
    if (img("cap_hosts")) s.addImage({ data: img("cap_hosts"), x: 3.1, y: 2.85, w: 4.6, h: 2.2, sizing: { type: "contain", w: 4.6, h: 2.2 } });
    table(s, ["Area", "Risk", "Reasoning"], K.risks.map((r) => [r.area, r.level, r.reason.length > 95 ? r.reason.slice(0, 92) + "..." : r.reason]), { x: 7.8, y: 2.9, w: 5.1, fontSize: 8, colW: [1.1, 0.7, 3.3] });
    table(s, ["Host", "Role", "Allocated", "Average", "Peak", "Avg %", "Peak %", "Window"], K.host_rows, { y: 5.2, fontSize: 8, colW: [1.6, 1.4, 1.1, 1.1, 1.1, 0.9, 0.9, 4.4] });
    commentBox(s, cm("capacity"), 6.4);
    const c2 = slide("Infrastructure Capacity Recommendations");
    table(c2, ["Processor", "Allocation", "Avg EPS", "Peak EPS", "Peak %", "CPU p95 %", "/store %", "Assessment"], K.processors, { y: 1.1, fontSize: 8, colW: [1.7, 1.2, 1.1, 1.1, 1.0, 1.2, 1.0, 4.2] });
    const y3 = 1.1 + 0.3 * (K.processors.length + 1) + 0.2;
    if (K.collectors.length) table(c2, ["Collector", "Event Processor", "Sources", "Avg", "Peak", "Throttles", "CPU p95 %", "Status"], K.collectors, { y: y3, fontSize: 8, colW: [1.7, 2.0, 0.9, 0.9, 0.9, 1.0, 1.1, 3.0] });
    else c2.addText("No separate Event Collector in this deployment: collection runs on the Console.", { x: 0.4, y: y3, w: 12.5, h: 0.3, fontSize: 9, color: GREY });
    const rows = K.storage_rows.map((r) => [r[0], r[2], r[3], r[4], r[5], r[6], r[7]]);
    table(c2, ["Storage host", "Used %", "Retention d", "Need GiB (range)", "Available GiB", "Shortfall GiB", "Sustainable d"], rows, { y: y3 + 0.3 * (K.collectors.length + 2) + 0.2, fontSize: 8, colW: [1.7, 1.0, 1.2, 2.6, 1.7, 1.7, 2.6] });
    c2.addText(K.decisions.map((d) => ({ text: `${d[0]}: ${d[1]} - ${d[2]}`, options: { bullet: true, breakLine: true } })), { x: 0.4, y: 5.55, w: 12.5, h: 0.8, fontSize: 8.5, color: "1F2328", valign: "top", fit: "shrink" });
    c2.addText(K.notes.join("  "), { x: 0.4, y: 6.45, w: 12.5, h: 0.5, fontSize: 8, color: GREY, valign: "top", fit: "shrink" });
    const st = slide("Storage Forecast");
    if (img("cap_storage")) st.addImage({ data: img("cap_storage"), x: 0.4, y: 1.1, w: 6.0, h: 3.2, sizing: { type: "contain", w: 6.0, h: 3.2 } });
    if (img("cap_trend")) st.addImage({ data: img("cap_trend"), x: 6.6, y: 1.1, w: 6.3, h: 2.6, sizing: { type: "contain", w: 6.3, h: 2.6 } });
    if (K.matrix.length) table(st, K.matrix[0], K.matrix.slice(1), { y: 4.3, fontSize: 8, colW: [2.6, 2.4, 2.4, 2.4, 2.4], rowH: 0.27 });
    st.addText(K.lvm.map((t) => ({ text: t, options: { bullet: true, breakLine: true } })), { x: 0.4, y: 5.95, w: 12.5, h: 0.95, fontSize: 8.5, color: GREY, valign: "top", fit: "shrink" });
    const op = slide("Capacity Planning Opportunities");
    if (K.opportunities.length) table(op, ["Recommendation type", "Opportunity", "Finding", "Priority", "Host"], K.opportunities.slice(0, 9), { y: 1.1, fontSize: 9, colW: [2.6, 2.4, 4.6, 1.2, 1.7] });
    else op.addText("No capacity opportunity is evidenced: the measured values are within the allocation and sizing limits.", { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
    op.addText("Recommendations are advice only. Quantities, SKUs and prices are not derived from the bundle.", { x: 0.4, y: 6.5, w: 12.5, h: 0.35, fontSize: 8, color: GREY });
    const hi = K.findings.filter((f) => f.severity === "critical" || f.severity === "high");
    for (let i = 0; i < hi.length; i += 3) {
      const d = slide(i === 0 ? "Capacity Findings (Critical and High)" : "Capacity Findings (continued)");
      table(d, ["Severity", "Host", "Finding", "Type", "First action"], hi.slice(i, i + 3).map((f) => [f.severity, f.host, f.title + " - " + f.observation.slice(0, 150), f.type, f.action.slice(0, 190)]), { y: 1.15, fontSize: 9, colW: [0.9, 1.1, 5.2, 1.7, 3.6] });
    }
  } else s.addText("EPS and capacity planning could not be assessed: the deployment topology or licence pool data was not present in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.8, fontSize: 16, color: GREY });
}

/* 9c Managed host health */
if (sec("hosts")) {
  const s = slide("Host Health Overview");
  const H = model.hosts || {};
  if (H.has_data) {
    const C = H.counts;
    kpi(s, 0.4, 1.1, 2.4, "Managed hosts", C.total);
    kpi(s, 3.0, 1.1, 2.4, "Healthy", C.healthy, "24A148");
    kpi(s, 5.6, 1.1, 2.4, "Warning", C.warning, "B88400");
    kpi(s, 8.2, 1.1, 2.4, "Critical", C.critical, "DA1E28");
    kpi(s, 10.8, 1.1, 2.1, "Not assessed", C.unknown, GREY);
    const col = { healthy: "24A148", warning: "B88400", critical: "DA1E28", unknown: "6F7782" };
    H.tiles.forEach((t, i) => {
      const x = 0.4 + (i % 4) * 3.15, y = 2.4 + Math.floor(i / 4) * 0.62;
      s.addShape(pptx.ShapeType.rect, { x, y, w: 3.0, h: 0.52, fill: { color: LIGHT }, line: { color: col[t.status], width: 1.5 } });
      s.addText([{ text: `${t.symbol} `, options: { bold: true, color: col[t.status] } }, { text: `${t.host} `, options: { bold: true, color: "1F2328" } },
        { text: `${t.role}${t.score === null ? "" : "  " + t.score}`, options: { color: GREY, fontSize: 9 } }], { x: x + 0.08, y, w: 2.85, h: 0.52, fontSize: 12, valign: "middle", fit: "shrink" });
    });
    const y0 = 2.4 + Math.ceil(Math.max(H.tiles.length, 1) / 4) * 0.62 + 0.15;
    table(s, ["Host", "Role", "Score", "Status", "CPU", "Disk", "Notif."], H.matrix, { y: y0, fontSize: 8, colW: [1.4, 1.7, 0.7, 1.1, 4.0, 1.5, 0.9] });
    if (H.notes.length) s.addText(H.notes.join("  "), { x: 0.4, y: 6.4, w: 12.5, h: 0.55, fontSize: 8, color: GREY, valign: "top", fit: "shrink" });
    commentBox(s, cm("hosts"), 6.3);
    const f = slide("Critical Hosts and Host Recommendations");
    if (H.critical.length) {
      f.addText("Critical host summary", { x: 0.4, y: 1.05, w: 6, h: 0.3, fontSize: 12, bold: true, color: NAVY });
      table(f, ["Host", "Role", "Score", "Why it is critical"], H.critical, { y: 1.4, fontSize: 9, colW: [1.2, 1.6, 0.8, 8.9] });
    } else f.addText("No managed host is in a critical state.", { x: 0.4, y: 1.1, w: 12, h: 0.4, fontSize: 14, color: GREY });
    if (H.recommendations.length) {
      f.addText("Host-specific recommendations", { x: 0.4, y: 3.5, w: 6, h: 0.3, fontSize: 12, bold: true, color: NAVY });
      table(f, ["Host", "Recommendation", "Reason"], H.recommendations, { y: 3.85, fontSize: 9, colW: [1.2, 6.5, 4.8] });
    }
    if (H.correlations.length) f.addText(H.correlations.map((t) => ({ text: t, options: { bullet: true, breakLine: true } })), { x: 0.4, y: 6.0, w: 12.5, h: 0.9, fontSize: 9, bold: true, color: "DA1E28", valign: "top", fit: "shrink" });
  } else s.addText("No managed host could be identified in the collected bundle.", { x: 0.5, y: 1.4, w: 12, h: 0.8, fontSize: 16, color: GREY });
}

/* 10 Licensing */
if (sec("licensing")) {
  const s = slide("Licensing");
  const L = model.licensing;
  if (L.has_data) {
    if (img("lic_eps")) s.addImage({ data: img("lic_eps"), x: 0.4, y: 1.15, w: 2.8, h: 1.8 });
    else s.addText("EPS: " + L.eps_meter, { x: 0.4, y: 1.4, w: 2.9, h: 1.2, fontSize: 12, bold: true, color: GREY, valign: "top", fit: "shrink" });
    if (img("lic_fpm")) s.addImage({ data: img("lic_fpm"), x: 0.4, y: 3.2, w: 2.8, h: 1.8 });
    else s.addText("FPM: " + L.fpm_meter, { x: 0.4, y: 3.45, w: 2.9, h: 1.2, fontSize: 12, bold: true, color: GREY, valign: "top", fit: "shrink" });
    table(s, ["Metric", "Allocated", "Entitlement", "Current", "Peak", "Usage (of allocation)", "Risk"], L.rows, { x: 3.5, y: 1.2, w: 9.4, fontSize: 11 });
    table(s, ["Attribute", "Value"], L.summary, { x: 3.5, y: 2.5, w: 9.4, fontSize: 10, colW: [2.2, 7.2] });
    if (L.calc && L.calc.length) table(s, ["License calculation", "Value"], L.calc.slice(0, 6), { x: 3.5, y: 3.9, w: 9.4, fontSize: 8, colW: [2.2, 7.2] });
    if (L.notes && L.notes.length) s.addText(L.notes.join(" "), { x: 3.5, y: 5.75, w: 9.4, h: 0.6, fontSize: 8, color: GREY, fit: "shrink" });
    if (L.discovery) s.addText(L.discovery, { x: 3.5, y: 6.4, w: 9.4, h: 0.3, fontSize: 7, color: GREY, fit: "shrink" });
  } else s.addText("No licence information was present in the collected bundle. " + (L.discovery || ""), { x: 0.5, y: 1.4, w: 12, h: 0.6, fontSize: 16, color: GREY });
  commentBox(s, cm("licensing"));
}

/* 10a Host-wise licensing (one row per current managed host) */
if (sec("licensing") && model.licensing.has_data && model.licensing.host_rows && model.licensing.host_rows.length) {
  const s = slide("Host-wise Licence Allocation and Risk");
  table(s, ["Host", "Type", "Allocated EPS", "Allocated FPM", "Latest EPS", "Average EPS", "Peak EPS", "Peak utilisation", "Period", "Risk"], model.licensing.host_rows, { x: 0.4, y: 1.1, w: 12.5, fontSize: 9, colW: [2.7, 1.5, 1.2, 1.2, 1.1, 1.1, 1.1, 1.2, 1.3, 1.1], rowH: 0.3 });
  if (model.licensing.host_note) s.addText(model.licensing.host_note, { x: 0.4, y: 6.0, w: 12.5, h: 0.7, fontSize: 9, color: GREY, valign: "top", fit: "shrink" });
}

/* 10b EPS licensing and capacity utilisation (inside the licensing section) */
if (sec("licensing") && model.eps && model.eps.has_data) {
  const E = model.eps;
  const s = slide("EPS Licensing & Capacity Utilization");
  const kw = 12.5 / E.kpi.length;
  E.kpi.forEach((k, i) => {
    const x = 0.4 + i * kw;
    s.addShape(pptx.ShapeType.rect, { x, y: 1.05, w: kw - 0.2, h: 1.0, fill: { color: LIGHT }, line: { color: "DDE1E6", width: 0.5 } });
    s.addText(String(k[1]), { x, y: 1.1, w: kw - 0.2, h: 0.55, align: "center", fontSize: 20, bold: true, color: NAVY, fit: "shrink" });
    s.addText(k[0], { x, y: 1.67, w: kw - 0.2, h: 0.3, align: "center", fontSize: 10, color: GREY });
  });
  if (img("eps_chart")) s.addImage({ data: img("eps_chart"), x: 0.4, y: 2.3, w: 7.9, h: 3.35, sizing: { type: "contain", w: 7.9, h: 3.35 } });
  s.addText("AI recommendation", { x: 8.5, y: 2.3, w: 4.4, h: 0.3, fontSize: 11, bold: true, color: NAVY });
  s.addText((E.scenario ? "Scenario " + E.scenario + " - " : "") + E.risk + " risk", { x: 8.5, y: 2.6, w: 4.4, h: 0.3, fontSize: 10, bold: true, color: GREY });
  s.addText(E.recommendation, { x: 8.5, y: 2.95, w: 4.4, h: 2.65, fontSize: 10, color: "1F2328", valign: "top", fit: "shrink" });
  s.addText(E.period + " - " + E.interval + ". " + E.threshold_note + ". Data coverage: " + (E.coverage || "n/a") + ".", { x: 0.4, y: 5.85, w: 12.5, h: 0.45, fontSize: 8.5, color: GREY, fit: "shrink" });
  if (E.source) s.addText("Source: " + E.source, { x: 0.4, y: 6.3, w: 12.5, h: 0.45, fontSize: 7.5, color: GREY, fit: "shrink" });
}

/* 11 Recommendations */
if (sec("recommendations")) {
  const s = slide("Top Recommendations");
  table(s, ["#", "Recommendation", "Severity", "Priority", "Key action"], model.recs.slice(0, 8).map((r) => [r.rank, r.title, r.severity, r.priority, r.action]), { fontSize: 9, colW: [0.4, 3.6, 1.0, 0.8, 6.7] });
  commentBox(s, cm("recommendations"));
}

/* 12 Action plan */
if (sec("next_steps")) {
  const s = slide("Action Plan");
  const cols = [["Immediate (0-7 days)", model.plan.immediate, "DA1E28"], ["Short term (30 days)", model.plan.short, "FF832B"], ["Medium term (60-90 days)", model.plan.medium, "0F62FE"]];
  cols.forEach(([h, items, c], i) => {
    const x = 0.4 + i * 4.2;
    s.addShape(pptx.ShapeType.rect, { x, y: 1.2, w: 4.0, h: 0.5, fill: { color: c } });
    s.addText(h, { x, y: 1.2, w: 4.0, h: 0.5, align: "center", fontSize: 13, bold: true, color: WHITE });
    s.addShape(pptx.ShapeType.rect, { x, y: 1.7, w: 4.0, h: 4.4, fill: { color: LIGHT }, line: { color: "DDE1E6", width: 0.5 } });
    s.addText(items.length ? items.map((t) => ({ text: t, options: { bullet: true, breakLine: true, paraSpaceAfter: 6 } })) : "No actions in this window", { x: x + 0.1, y: 1.8, w: 3.8, h: 4.2, fontSize: 10, color: "1F2328", valign: "top", fit: "shrink" });
  });
}

/* 13 Next steps */
if (sec("next_steps")) {
  const s = slide("Next Steps");
  s.addText(model.next_steps.map((t, i) => ({ text: t, options: { bullet: { type: "number" }, breakLine: true, paraSpaceAfter: 10 } })), { x: 0.6, y: 1.3, w: 12, h: 4.8, fontSize: 16, color: "1F2328", valign: "top", fit: "shrink" });
  commentBox(s, cm("next_steps"));
}

pptx.writeFile({ fileName: outPath }).then(() => process.exit(0)).catch((e) => { console.error(e); process.exit(1); });
