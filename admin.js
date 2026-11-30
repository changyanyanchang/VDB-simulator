"use strict";

const $ = (id) => document.getElementById(id);
const views = {
  catalog: ["数据组目录", "查看各数据组的交换权限，选择样本推送至数据底座。"],
  batches: ["推送记录", "查看 VDB 场景推送批次、成员回执和失败原因。"],
  results: ["回传成果", "以协同接收方身份打开成果包，读回文件并核对内容。"],
};
const directions = {push: "场景推送", download: "底座下载", upload: "成果回传"};
const state = {catalog: null, view: "", request: 0, instance: null};

function el(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function button(text, classes, action) {
  const b = el("button", classes, text);
  b.type = "button";
  b.addEventListener("click", action);
  return b;
}

function option(value, text) {
  const opt = el("option", "", text);
  opt.value = value;
  return opt;
}

function notice(message, failed = false) {
  return el("div", failed ? "notice error" : "notice", message);
}

function empty(title, message) {
  const box = el("div", "empty");
  box.append(el("b", "", title), message);
  return box;
}

function displayBytes(size) {
  return Number(size).toLocaleString("zh-CN") + " 字节";
}

async function api(path, body) {
  const settings = {cache: "no-store", credentials: "same-origin"};
  if (body) {
    settings.method = "POST";
    settings.headers = {"Content-Type": "application/json", "X-CSRF-Token": state.catalog.csrf};
    settings.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, settings);
  } catch {
    throw new Error("无法连接本机管理服务，请检查服务状态后刷新。");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "管理请求失败（HTTP " + response.status + "）。");
  return data;
}

function section(title) {
  const box = el("section");
  box.append(el("h3", "", title));
  return box;
}

function metadata(items) {
  const list = el("dl", "file-detail");
  for (const [key, value] of items) {
    list.append(el("dt", "", key), el("dd", "mono", value || "—"));
  }
  return list;
}

function openDetail(kind, title, ...contents) {
  $("detail-kind").textContent = kind;
  $("detail-title").textContent = title;
  $("detail-body").replaceChildren(...contents);
  const dialog = $("detail");
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  $("detail-close").focus({preventScroll: true});
}

function permission(group, direction) {
  if (group.permissions[direction]) return el("span", "tag yes", "允许");
  if (group.kind === "metadata") return el("span", "tag no", "随资源");
  if (group.kind === "unregistered") return el("span", "tag pending", "待登记");
  if (group.formats[direction] === "待确认") return el("span", "tag pending", "待确认");
  return el("span", "tag no", "未开放");
}

function renderCatalog() {
  if (!state.catalog) return;
  const {groups, software, version, projectId} = state.catalog;
  $("total-count").textContent = groups.length;
  $("field-count").textContent = "共 " + groups.reduce((n, g) => n + g.fields.length, 0) + " 个数据项";
  for (const direction of Object.keys(directions)) {
    $(direction + "-count").textContent = groups.filter(g => g.permissions[direction]).length;
  }
  $("catalog-context").textContent = [software, version, projectId].filter(Boolean).join(" · ");
  const term = $("search").value.trim().toLocaleLowerCase();
  const filter = $("permission-filter").value;
  const shown = groups.filter(group => {
    const matches = (group.name + " " + group.code).toLocaleLowerCase().includes(term);
    if (filter === "limited") return matches && Object.values(group.permissions).includes(false);
    return matches && (filter === "all" || group.permissions[filter]);
  });
  const rows = document.createDocumentFragment();
  for (const group of shown) {
    const row = el("tr");
    const name = el("td");
    const link = button(group.name, "group-link", () => groupDetail(group));
    link.dataset.groupId = group.id;
    name.append(link, el("span", "subcode", group.code || "未登记独立编码"));
    row.append(name);
    for (const direction of Object.keys(directions)) {
      const cell = el("td");
      cell.append(permission(group, direction));
      row.append(cell);
    }
    row.append(el("td", "align-right sample-count", group.samples.length));
    rows.append(row);
  }
  $("group-rows").replaceChildren(rows);
  $("catalog-empty").textContent = "没有符合条件的数据组。请调整名称、编码或权限筛选。";
  $("catalog-empty").hidden = shown.length !== 0;
  $("row-count").textContent = "显示 " + shown.length + " / " + groups.length + " 组";
}

function fieldTable(group) {
  const detail = el("details", "field-detail");
  detail.append(el("summary", "", "数据项清单（" + group.fields.length + "）"));
  if (!group.fields.length) {
    detail.append(empty("暂无字段清单", "当前数据组未列出字段。"));
    return detail;
  }
  const scroll = el("div", "scroll-table");
  scroll.tabIndex = 0;
  scroll.setAttribute("aria-label", "可横向滚动的数据项表");
  const table = el("table", "field-table");
  const header = table.createTHead().insertRow();
  for (const title of ["原表行", "数据项 / 编码", "类型", "单位", "要求"]) {
    const cell = el("th", "", title);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  for (const field of group.fields) {
    const row = body.insertRow();
    const title = el("td", "", field.name || "—");
    if (field.code) title.append(el("span", "subcode", field.code));
    row.append(el("td", "mono", field.row), title);
    for (const value of [field.type, field.unit, field.requirement]) row.append(el("td", "", value || "—"));
  }
  scroll.append(table);
  detail.append(scroll);
  return detail;
}

function groupDetail(group) {
  const top = el("div", "group-meta");
  top.append(el("span", "mono", group.code || "未登记独立编码"), "项目表第 " + group.id + " 行");
  const grants = section("交换权限与格式");
  const grid = el("div", "permissions");
  for (const [key, title] of Object.entries(directions)) {
    const grant = el("div");
    grant.append(el("span", "", title), permission(group, key), el("small", "", group.formats[key] || "—"));
    grid.append(grant);
  }
  grants.append(grid);
  if (group.reason) grants.append(el("p", "muted", group.reason));

  const samples = section("可见样本（" + group.samples.length + "）");
  const inputs = [];
  const feedback = el("div", "live-notice");
  feedback.setAttribute("role", "status");
  let sending = false;
  const send = button("推送至数据底座", "btn primary", async () => {
    const ids = inputs.filter(c => c.checked).map(c => c.dataset.sampleId);
    if (sending || !ids.length || !group.permissions.push) return;
    sending = true;
    feedback.replaceChildren();
    update();
    try {
      const batch = await api("/api/push", {sampleIds: ids});
      const failed = batch.members.filter(m => m.status !== "SUCCESS");
      feedback.replaceChildren(notice("批次 " + batch.batchId + " 已返回 " + batch.members.length
        + " 条场景回执。" + (failed.length ? "请查看未成功成员的详情。" : "可在数据底座中接收这批资源。"), failed.length > 0));
      feedback.append(button("查看本次回执", "btn secondary", () => batchDetail(batch)));
      for (const input of inputs) input.checked = false;
    } catch (err) {
      feedback.replaceChildren(notice(err.message + " 如已提交过推送，可先刷新推送记录核对批次。", true));
    } finally {
      sending = false;
      update();
    }
  });
  send.id = "push-selected";
  function update() {
    const count = inputs.filter(c => c.checked).length;
    for (const input of inputs) input.disabled = sending || !group.permissions.push;
    send.disabled = sending || !group.permissions.push || count === 0;
    send.textContent = sending ? "正在推送…" : "推送至数据底座" + (count ? "（" + count + "）" : "");
  }
  for (const sample of group.samples) {
    const label = el("label", "sample-option");
    const check = el("input");
    check.type = "checkbox";
    check.dataset.sampleId = sample.id;
    check.addEventListener("change", update);
    inputs.push(check);
    const desc = el("span");
    desc.append(el("strong", "", sample.name), el("span", "subcode", sample.fileName + " · " + displayBytes(sample.bytes)),
      el("span", "subcode", "资源 " + sample.id));
    label.append(check, desc);
    samples.append(label);
  }
  if (!group.samples.length) samples.append(el("p", "muted", "当前登记下没有可选择的样本。"));
  if (group.permissions.push && inputs.length) {
    const actions = el("div", "detail-actions");
    actions.append(send);
    samples.append(actions);
  }
  samples.append(feedback);
  update();
  openDetail("数据组详情", group.name, top, grants, samples, fieldTable(group));
}

function record(name, sub, end, key, id, action) {
  const row = el("div", "record-row");
  const main = el("div");
  const link = button(name, "row-link", action);
  link.dataset[key] = id;
  main.append(link, el("span", "subcode", sub));
  row.append(main, button(end, "row-end record-action", action));
  return row;
}

function renderBatches(batches) {
  $("batch-count").textContent = batches.length + " 个批次";
  $("batch-list").replaceChildren(...batches.map(batch => record(batch.batchId,
    "成员 " + batch.members.length + " 项 · 场景回执成功 " + batch.members.filter(m => m.status === "SUCCESS").length + " 项",
    "查看回执", "batchId", batch.batchId, () => batchDetail(batch))));
  if (!batches.length) $("batch-list").append(empty("暂无推送记录", "在数据组目录中选择允许推送的样本后，批次会出现在这里。"));
}

function batchDetail(batch) {
  const members = section("场景回执（" + batch.members.length + "）");
  for (const member of batch.members) {
    const card = el("div", "member");
    const label = member.status === "SUCCESS" ? "成功" : member.status === "FAIL" ? "失败" : "状态";
    const style = member.status === "SUCCESS" ? "yes" : member.status === "FAIL" ? "error" : "pending";
    card.append(el("strong", "", member.name), el("div", "subcode", member.code),
      el("span", "tag " + style, label + " · " + member.status),
      metadata([["资源标识", member.resourceId], ["业务对象 BO", member.bo], ["对象类型 BOT", member.bot]]));
    if (member.errorDetail) card.append(notice(member.errorDetail, true));
    members.append(card);
  }
  openDetail("推送批次", batch.batchId, el("p", "muted", "此处显示 VDB 平台处理场景推送的回执。解析入库结果请在数据底座的工区中查看。"), members);
}

function renderResults(results) {
  $("result-count").textContent = results.length + " 项成果";
  $("result-list").replaceChildren(...results.map(result => record(result.name,
    (result.packageName || result.packageId) + " · " + result.code + " · " + result.files.length + " 个文件",
    "查看文件", "resultId", result.id, () => resultDetail(result))));
  if (!results.length) $("result-list").append(empty("尚未收到回传成果", "在数据底座中向协同接收方回传成果后，刷新查看成果包和文件。"));
}

function resultDetail(result) {
  const metadataSection = section("接收信息");
  metadataSection.append(metadata([["成果包", result.packageName], ["成果包标识", result.packageId], ["资源标识", result.id],
    ["数据组编码", result.code], ["业务对象 BO", result.bo], ["对象类型 BOT", result.bot]]));
  const files = section("成果文件（" + result.files.length + "）");
  for (const file of result.files) files.append(fileCard(result, file));
  if (!result.files.length) files.append(el("p", "muted", "接收方尚未列出此成果的文件成员。"));
  openDetail("回传成果", result.name, metadataSection, files);
}

function labeledControl(text, input) {
  const label = el("label", "", text);
  label.append(input);
  return label;
}

function downloadAddress(path) {
  const url = new URL(path, window.location.origin);
  if (url.origin !== window.location.origin || url.pathname !== "/api/download") {
    throw new Error("成果文件的下载地址无效。");
  }
  return url.href;
}

async function compareLocal(url, file) {
  const response = await fetch(url, {cache: "no-store", credentials: "same-origin"});
  if (!response.ok || !response.body) throw new Error("读取成果文件失败，无法与本机文件核对。");
  const reader = response.body.getReader();
  let offset = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) return offset === file.size;
      if (offset + value.length > file.size) return false;
      const bytes = new Uint8Array(await file.slice(offset, offset + value.length).arrayBuffer());
      if (!value.every((byte, index) => byte === bytes[index])) return false;
      offset += value.length;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

function verificationOutput(file, check, method, label) {
  const box = document.createDocumentFragment();
  box.append(notice(check.valid ? "格式校验通过。" + check.diagnostic : "格式校验未通过。" + check.diagnostic, !check.valid));
  const compared = check.comparison === "match" || check.comparison === "different";
  const suffix = method === "file" ? "逐字节" : method === "sha" ? "SHA-256" :
    String(check.format).toLowerCase() === "json" ? "JSON 结构与值" : "文件内容";
  if (compared) {
    box.append(notice("与「" + label + "」" + suffix + (check.comparison === "match" ? "一致。" : "不同。"), check.comparison === "different"));
  } else {
    box.append(el("p", "muted", "本次只检查接收文件的格式并计算摘要。选择参考样本、本机文件或摘要可核对内容。"));
  }
  box.append(metadata([["接收文件名", check.name], ["格式", String(check.format || "—").toUpperCase()],
    ["文件大小", displayBytes(check.bytes)], ["SHA-256", check.sha256]]));
  if (check.preview) {
    const preview = el("details", "field-detail");
    preview.append(el("summary", "", "查看文件开头"), el("pre", "", check.preview));
    box.append(preview);
  }
  const link = el("a", "btn secondary", "下载接收端原文件");
  link.href = downloadAddress(check.downloadUrl);
  link.download = check.name || "";
  link.dataset.downloadFileId = file.id;
  box.append(link);
  return box;
}

function fileCard(result, file) {
  const card = el("div", "file-card");
  const heading = el("h4", "", file.name || "成果文件");
  card.append(heading, el("div", "subcode", file.id));
  const form = el("form", "form-grid");
  const mode = el("select");
  const samples = state.catalog.groups.filter(g => g.code === result.code).flatMap(g => g.samples);
  mode.append(option("format", "只检查格式与摘要"));
  if (samples.length) mode.append(option("sample", "与同组参考样本核对"));
  mode.append(option("file", "与本机文件逐字节核对"), option("sha", "核对已知 SHA-256"));
  const sampleSelect = el("select");
  for (const sample of samples) sampleSelect.append(option(sample.id, sample.name + " · " + sample.fileName));
  const localFile = el("input");
  localFile.type = "file";
  const sha = el("input");
  sha.type = "text";
  sha.placeholder = "输入 64 位十六进制摘要";
  sha.pattern = "[0-9a-fA-F]{64}";
  sha.maxLength = 64;
  sha.spellcheck = false;
  sha.autocomplete = "off";
  const controls = {sample: sampleSelect, file: localFile, sha};
  const labels = {
    sample: labeledControl("参考样本", sampleSelect),
    file: labeledControl("参考文件（仅在浏览器中读取）", localFile),
    sha: labeledControl("参考文件 SHA-256", sha),
  };
  const submit = el("button", "btn primary", "读取并核对文件");
  submit.dataset.verifyFileId = file.id;
  submit.type = "submit";
  const actions = el("div", "detail-actions");
  actions.append(submit);
  const output = el("div", "verify-output");
  output.setAttribute("role", "status");
  let verifying = false;
  function syncControls() {
    mode.disabled = verifying;
    for (const [key, input] of Object.entries(controls)) {
      labels[key].hidden = mode.value !== key;
      input.disabled = mode.value !== key || verifying;
      input.required = mode.value === key;
    }
    submit.disabled = verifying;
    submit.textContent = verifying ? "正在读回并核对…" : "读取并核对文件";
  }
  form.addEventListener("change", () => {
    output.replaceChildren();
    syncControls();
  });
  sha.addEventListener("input", () => output.replaceChildren());
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (verifying || !form.reportValidity()) return;
    const method = mode.value;
    const payload = {packageId: result.packageId, resourceId: result.id, fileId: file.id};
    let label = "";
    if (method === "sample") {
      payload.sampleId = sampleSelect.value;
      label = sampleSelect.selectedOptions[0].textContent;
    } else if (method === "sha") {
      payload.expectedSha256 = sha.value;
      label = "参考摘要";
    }
    verifying = true;
    syncControls();
    output.replaceChildren();
    try {
      const check = await api("/api/verify", payload);
      if (method === "file") {
        const reference = localFile.files[0];
        label = reference.name;
        check.comparison = await compareLocal(downloadAddress(check.downloadUrl), reference) ? "match" : "different";
      }
      heading.textContent = check.name || "成果文件";
      output.replaceChildren(verificationOutput(file, check, method, label));
    } catch (err) {
      output.replaceChildren(notice(err.message, true));
    } finally {
      verifying = false;
      syncControls();
    }
  });
  form.append(labeledControl("核对方式", mode), ...Object.values(labels), actions);
  syncControls();
  card.append(form, output);
  return card;
}

function activeView() {
  const value = window.location.hash.slice(1);
  return Object.hasOwn(views, value) ? value : "catalog";
}

async function loadView() {
  const request = ++state.request;
  const view = activeView();
  const navigated = view !== state.view;
  state.view = view;
  if ($("detail").open) $("detail").close();
  for (const key of Object.keys(views)) {
    $(key + "-view").hidden = key !== view;
    if (key === view) $("nav-" + key).setAttribute("aria-current", "page");
    else $("nav-" + key).removeAttribute("aria-current");
  }
  $("page-title").textContent = $("crumb").textContent = views[view][0];
  $("page-desc").textContent = views[view][1];
  document.title = views[view][0] + " · VDB 本地管理台";
  if (navigated) window.scrollTo(0, 0);
  $("global-error").hidden = true;
  $("refresh").disabled = true;
  $("main").setAttribute("aria-busy", "true");
  const connection = $("connection");
  connection.dataset.state = "loading";
  connection.querySelector("span").textContent = "正在读取服务";
  const recordList = view === "batches" ? $("batch-list") : view === "results" ? $("result-list") : null;
  if (recordList) {
    recordList.replaceChildren(el("p", "empty", "正在读取…"));
    $(view === "batches" ? "batch-count" : "result-count").textContent = "";
  }
  try {
    const [catalog, list] = await Promise.all([
      api("/api/catalog"),
      view === "catalog" ? Promise.resolve(null) : api("/api/" + view),
    ]);
    if (request !== state.request) return;
    state.catalog = catalog;
    renderCatalog();
    if (view === "batches") renderBatches(list.batches);
    if (view === "results") renderResults(list.results);
    connection.dataset.state = "online";
    connection.querySelector("span").textContent = "本机服务已连接";
    $("announcement").textContent = views[view][0] + "已更新";
  } catch (err) {
    if (request !== state.request) return;
    connection.dataset.state = "error";
    connection.querySelector("span").textContent = "读取失败";
    $("global-error").textContent = err.message;
    $("global-error").hidden = false;
    if (recordList) recordList.replaceChildren(empty("读取失败", "刷新可重新读取当前接收方的数据。"));
    if (view === "catalog") {
      state.catalog = null;
      $("group-rows").replaceChildren();
      for (const key of ["total-count", "push-count", "download-count", "upload-count"]) $(key).textContent = "—";
      $("field-count").textContent = "未读取到数据项";
      $("catalog-context").textContent = $("row-count").textContent = "";
      $("catalog-empty").hidden = false;
      $("catalog-empty").textContent = "未能取得数据组和当前权限，请刷新重试。";
    }
  } finally {
    if (request === state.request) {
      $("refresh").disabled = false;
      $("main").removeAttribute("aria-busy");
    }
  }
}

$("refresh").addEventListener("click", loadView);
$("search").addEventListener("input", renderCatalog);
$("permission-filter").addEventListener("change", renderCatalog);
$("detail-close").addEventListener("click", () => $("detail").close());
window.addEventListener("hashchange", loadView);
loadView();
