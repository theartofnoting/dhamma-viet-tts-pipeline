// AON: chỉ là "cò súng". Đọc phiếu trên Drive rồi gọi GitHub Actions; mọi việc nặng và mọi lần gọi Gemini làm bằng Python ở đó.
// Dán thành MỘT tệp mới, đặt AON_GITHUB_TOKEN trong Script Properties, chạy aonPhieuBat một lần. Không xóa tệp nào.
var aonPhieuCfg = { MAX_USD_PHIEU: 0.02, MAX_USD_THANG: 0.30 };  // chỉ chủ trang sửa
var aonPhieuRuns = "https://api.github.com/repos/theartofnoting/dhamma-viet-tts-pipeline/actions/workflows/aon-error-job.yml/";

function aonPhieuBat() {
  aonPhieuLocked_(() => {
    const root = aonPhieuRoot_(true);
    if (!aonPhieuTriggers_().length) ScriptApp.newTrigger("aonPhieuTheoDoi").timeBased().everyMinutes(10).create();
    aonPhieuStep_();
    Logger.log("Đã bật. Bỏ phiếu vào thư mục " + root.getName() + "/PHIEU.");
  });
}
function aonPhieuTheoDoi() { aonPhieuLocked_(aonPhieuStep_); }
function aonPhieuTat() { aonPhieuTriggers_().forEach(t => ScriptApp.deleteTrigger(t)); Logger.log("Đã tắt lịch."); }
function aonPhieuTriggers_() { return ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === "aonPhieuTheoDoi"); }
function aonPhieuFail_(code) { throw Error("AON_PHIEU_" + code); }
// Lỗi chỉ ghi mã, vì thông báo của Apps Script có thể chứa ID Drive.
function aonPhieuCode_(e) { return /^AON_PHIEU_[A-Z0-9_]+$/.test(e && e.message) ? e.message : "LOI_KHONG_RO"; }
function aonPhieuLocked_(work) {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;
  try { work(); } catch (e) { Logger.log("AON_PHIEU dừng: " + aonPhieuCode_(e)); } finally { lock.releaseLock(); }
}
function aonPhieuAll_(iterator) {
  const out = [];
  while (iterator.hasNext()) { const item = iterator.next(); if (!item.isTrashed()) out.push(item); }
  return out;
}
function aonPhieuOne_(iterator) {
  const found = aonPhieuAll_(iterator);
  if (found.length > 1) aonPhieuFail_("TRUNG_TEN_TREN_DRIVE");
  return found[0] || null;
}
// Đúng chủ, không người xem, không chia sẻ bằng đường dẫn, người sửa nhiều nhất là MỘT service account. Không chắc thì từ chối.
function aonPhieuPrivate_(item, owner) {
  try {
    const editors = item.getEditors().map(u => u.getEmail());
    return !!owner && item.getOwner().getEmail() === owner && item.getSharingAccess() === DriveApp.Access.PRIVATE &&
      !item.getViewers().length && editors.length <= 1 && editors.every(e => /\.iam\.gserviceaccount\.com$/.test(e));
  } catch (e) { return false; }
}
function aonPhieuRoot_(create) {
  const props = PropertiesService.getScriptProperties();
  let id = props.getProperty("AON_PHIEU_FOLDER");
  if (!id) {
    if (!create) aonPhieuFail_("CHUA_BAT");
    const top = DriveApp.getRootFolder();
    id = (aonPhieuOne_(top.getFoldersByName("AON_PHIEU_VIEC")) || top.createFolder("AON_PHIEU_VIEC")).getId();
    props.setProperty("AON_PHIEU_FOLDER", id);
  }
  const root = DriveApp.getFolderById(id);
  if (root.isTrashed()) aonPhieuFail_("THU_MUC_TRONG_THUNG_RAC");
  if (create && aonPhieuPrivate_(root, root.getOwner().getEmail()))
    ["PHIEU", "KET_QUA"].forEach(name => aonPhieuOne_(root.getFoldersByName(name)) || root.createFolder(name));
  return root;
}
function aonPhieuStep_() {
  const root = aonPhieuRoot_(false), owner = root.getOwner().getEmail();
  const shared = () => Logger.log("Thư mục đang được chia sẻ rộng: không làm gì cả.");
  if (!aonPhieuPrivate_(root, owner)) return shared();
  const box = aonPhieuOne_(root.getFoldersByName("PHIEU")), out = aonPhieuOne_(root.getFoldersByName("KET_QUA"));
  if (!box || !out) aonPhieuFail_("THIEU_THU_MUC");
  if (![box, out].every(f => aonPhieuPrivate_(f, owner))) return shared();
  // Sổ: mất hoặc hỏng mà KET_QUA đã có tệp thì dừng, không làm lại từ đầu.
  const found = aonPhieuAll_(root.getFilesByName("so_phieu.json"));
  if (found.length > 1) aonPhieuFail_("SO_PHIEU_TRUNG");
  if (!found.length && out.getFiles().hasNext()) aonPhieuFail_("SO_PHIEU_MAT");
  let file = found[0], old = "", so = { v: 1, thay: {}, ids: {}, cam: {}, viec: {} };
  if (file) {
    if (!aonPhieuPrivate_(file, owner)) aonPhieuFail_("SO_PHIEU_DANG_CHIA_SE");
    try { old = file.getBlob().getDataAsString("UTF-8"); so = JSON.parse(old); } catch (e) { aonPhieuFail_("SO_PHIEU_HONG"); }
    if (!so || so.v !== 1 || !so.thay || !so.ids || !so.cam || !so.viec) aonPhieuFail_("SO_PHIEU_HONG");
  }
  const save = () => {
    const text = JSON.stringify(so);
    if (text === old) return false;
    if (file) file.setContent(text); else file = root.createFile("so_phieu.json", text, MimeType.PLAIN_TEXT);
    old = text;
    return true;
  };
  aonPhieuTickets_(so, box, out, owner);
  const jobs = Object.keys(so.viec).map(id => so.viec[id]);
  jobs.filter(aonPhieuBusy_).forEach(job => {
    try { aonPhieuPoll_(job); } catch (e) { Logger.log("Chưa hỏi thăm được: " + aonPhieuCode_(e)); }
  });
  const next = jobs.filter(j => j.st === "CHO").sort((a, b) => a.seq - b.seq)[0];
  if (next && !jobs.some(aonPhieuBusy_)) aonPhieuDispatch_(next, save);
  aonPhieuStatus_(root, so, save());
}
function aonPhieuBusy_(job) { return job.st === "STARTED" || job.st === "CHAY"; }
function aonPhieuHas_(map, key) { return Object.prototype.hasOwnProperty.call(map, key); }
// Tiền của tháng UTC: việc chờ hoặc đang chạy giữ chỗ bằng max_usd, việc đã dừng tính số Python báo.
function aonPhieuMonth_(so, skip) {
  const month = new Date().toISOString().slice(0, 7);
  return Object.keys(so.viec).filter(id => id !== skip && so.viec[id].thang === month).map(id => so.viec[id])
    .reduce((s, j) => s + (j.st === "CHO" || aonPhieuBusy_(j) ? Math.max(j.usd, j.max_usd) : j.usd), 0);
}
// Mỗi phiếu đúng một lần, theo mã và theo nội dung. Nhận việc trước, rồi DUNG, rồi TIEP_TUC.
function aonPhieuTickets_(so, box, out, owner) {
  const fresh = [], stopped = [], now = Date.now();
  const each = (list, work) => list.forEach(x => {
    try { work(x); } catch (e) { Logger.log("Một phiếu chưa xử lý được, lượt sau thử lại: " + aonPhieuCode_(e)); }
  });
  each(aonPhieuAll_(box.getFiles()), file => {
    const sha = aonTextSha_(file.getBlob().getBytes());
    if (aonPhieuHas_(so.thay, sha) || fresh.some(x => x.sha === sha)) return;
    const x = { sha: sha, t: null, ly: "", raw: "" };
    if (!aonPhieuPrivate_(file, owner)) x.ly = "SAI_CHU_HOAC_DANG_CHIA_SE";
    else {
      try { x.raw = file.getBlob().getDataAsString("UTF-8").replace(/^\uFEFF/, ""); x.t = JSON.parse(x.raw); }
      catch (e) { x.ly = "JSON_HONG"; }
    }
    fresh.push(x);
  });
  const order = x => (x.t && x.t.lenh === "DUNG" ? "1" : x.t && x.t.lenh === "TIEP_TUC" ? "2" : "0") + String(x.t && x.t.tao_luc_utc);
  each(fresh.sort((a, b) => order(a) < order(b) ? -1 : 1), x => {
    const id = x.t && /^\d\.\d{3}-\d{8}T\d{6}Z$/.test(x.t.phieu_id) ? x.t.phieu_id : "";
    const ly = x.ly || (id && aonPhieuHas_(so.ids, id) ? "PHIEU_ID_TRUNG" : aonPhieuAccept_(so, x, out, stopped, now));
    so.thay[x.sha] = { id: x.ly ? "" : id, ly: ly, luc: new Date(now).toISOString() };
    if (!x.ly && id) so.ids[id] = true;
  });
}
// Chỉ kiểm phần cò súng cần; Python kiểm lại toàn bộ bảng luật trước khi làm.
function aonPhieuAccept_(so, x, out, stopped, now) {
  const t = x.t;
  if (!t || ["CHUAN_BI", "CHAY", "DUNG", "TIEP_TUC"].indexOf(t.lenh) < 0) return "SAI_TRUONG";
  const order = t.lenh === "DUNG" || t.lenh === "TIEP_TUC";
  if (order && Object.keys(t).sort().join() !== "job_id,lenh,phieu_id,talk,tao_luc_utc,v") return "SAI_TRUONG";
  if (t.v !== 1 || !/^\d\.\d{3}-\d{8}T\d{6}Z$/.test(t.phieu_id) || !/^\d\.\d{3}$/.test(t.talk) ||
      !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$/.test(t.tao_luc_utc) || !isFinite(Date.parse(t.tao_luc_utc))) return "SAI_KIEU";
  const age = now - Date.parse(t.tao_luc_utc);
  if (age > 7 * 86400000) return "HET_HAN";
  if (age < -86400000) return "TUONG_LAI";
  const id = t.lenh === "CHUAN_BI" ? t.phieu_id : t.job_id;
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$/.test(id) && !(t.lenh === "DUNG" && id === "*")) return "SAI_KIEU";
  if (t.lenh === "DUNG") {
    if (id !== "*" && !aonPhieuHas_(so.viec, id)) so.cam[id] = true;
    Object.keys(so.viec).filter(k => id === "*" || k === id).forEach(k => {
      DriveApp.getFileById(so.viec[k].co).setContent('{"dung":true}');
      stopped.push(k);
      if (so.viec[k].st === "CHO") so.viec[k].st = "DUNG";
    });
    return "";
  }
  const month = new Date(now).toISOString().slice(0, 7);
  if (t.lenh === "TIEP_TUC") {
    const job = aonPhieuHas_(so.viec, id) ? so.viec[id] : null;
    if (!job) return "KHONG_CO_VIEC";
    if (stopped.indexOf(id) >= 0) return "DUNG_THANG";
    if (job.st === "HOLD" || job.st === "LOI") return "CAN_PHIEU_CHAY_MOI";
    if (job.st !== "DUNG") return "KHONG_DANG_DUNG";
    if (aonPhieuMonth_(so, id) + Math.max(job.usd, job.max_usd) > aonPhieuCfg.MAX_USD_THANG) return "VUOT_TRAN_THANG";
    DriveApp.getFileById(job.co).setContent('{"dung":false}');
    Object.assign(job, { st: "CHO", thang: month, ghi_chu: "" });
    return "";
  }
  if (aonPhieuHas_(so.viec, id)) return "JOB_TRUNG";
  if (aonPhieuHas_(so.cam, id)) return "DA_DUNG";
  const usd = t.lenh === "CHAY" ? t.max_usd : 0;
  if (typeof usd !== "number" || !(usd >= 0)) return "SAI_KIEU";
  if (usd > aonPhieuCfg.MAX_USD_PHIEU) return "VUOT_TRAN_PHIEU";
  if (usd > 0 && !(t.duyet && typeof t.duyet.loi === "string" && t.duyet.loi.trim())) return "THIEU_DUYET";
  if (usd > 0 && aonPhieuMonth_(so) + usd > aonPhieuCfg.MAX_USD_THANG) return "VUOT_TRAN_THANG";
  // Service account không tự tạo được tệp: tạo sẵn mọi tệp Python sẽ ghi. Biên nhận tính tiền gom theo bài.
  const make = (name, text) => (aonPhieuOne_(out.getFilesByName(name)) || out.createFile(name, text, MimeType.PLAIN_TEXT)).getId();
  make("aon_" + t.phieu_id + ".phieu.json", JSON.stringify({ nhan_luc_utc: new Date(now).toISOString(), phieu: x.raw }));
  make("aon_talk_" + t.talk + ".zip", "");
  make("aon_" + id + ".zip", "");
  so.viec[id] = { job_id: id, loai: t.lenh, talk: t.talk, phieu: t.phieu_id, st: "CHO", seq: Object.keys(so.viec).length, lan: 0,
    max_usd: usd, usd: 0, thang: month, ghi_chu: "", kq: make("aon_" + id + ".ket_qua.json", "{}"),
    co: make("aon_" + id + ".dung.json", '{"dung":false}') };
  return "";
}
function aonPhieuToken_() {
  return PropertiesService.getScriptProperties().getProperty("AON_GITHUB_TOKEN") || aonPhieuFail_("THIEU_GITHUB_TOKEN");
}
function aonPhieuGithub_(path, body) {
  const opt = { method: body ? "post" : "get", muteHttpExceptions: true, followRedirects: false,
    headers: { Authorization: "Bearer " + aonPhieuToken_(), Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28" } };
  if (body) Object.assign(opt, { contentType: "application/json", payload: JSON.stringify(body) });
  return UrlFetchApp.fetch(aonPhieuRuns + path, opt);
}
// Ghi STARTED trước khi gọi. Không rõ kết quả thì chỉ tìm theo tên lượt chạy, KHÔNG gọi lại.
function aonPhieuDispatch_(job, save) {
  aonPhieuToken_();
  DriveApp.getFileById(job.kq).setContent("{}");
  Object.assign(job, { st: "STARTED", lan: job.lan + 1, luc: new Date().toISOString() });
  save();
  let code = 0;
  try {
    code = aonPhieuGithub_("dispatches", { ref: "main", inputs: { talk: job.talk, phieu: job.phieu, lan: String(job.lan) } }).getResponseCode();
  } catch (e) {}
  if (code >= 200 && code < 300) job.st = "CHAY";
  else if (code >= 400 && code < 500 && code !== 408) Object.assign(job, { st: "DUNG", ghi_chu: "GITHUB_TU_CHOI_" + code });
  else Logger.log("Chưa rõ GitHub đã nhận chưa: sẽ tìm theo tên lượt chạy.");
}
function aonPhieuPoll_(job) {
  const res = aonPhieuGithub_("runs?event=workflow_dispatch&per_page=100");
  if (res.getResponseCode() !== 200) aonPhieuFail_("GITHUB_HTTP_" + res.getResponseCode());
  const title = "AON phieu " + job.phieu + " #" + job.lan, age = Date.now() - Date.parse(job.luc);
  const run = JSON.parse(res.getContentText()).workflow_runs.filter(r => r.display_title === title)[0];
  const spentAll = Math.max(job.usd, job.max_usd);  // không rõ đã tiêu bao nhiêu thì tính hết trần
  if (!run || run.status !== "completed") {
    if (run) job.st = "CHAY";
    if (age > (run ? 24 : 1) * 3600000) Object.assign(job, { st: "HOLD", usd: spentAll, ghi_chu: run ? "QUA_24H" : "KHONG_THAY_LUOT_CHAY" });
    return;
  }
  let r = {};
  try { r = JSON.parse(DriveApp.getFileById(job.kq).getBlob().getDataAsString("UTF-8")); } catch (e) {}
  if (["XONG", "DUNG", "HOLD", "LOI"].indexOf(r.trang_thai) < 0) {  // chết giữa chừng: cho phép tiếp tục
    Object.assign(job, { st: "DUNG", usd: spentAll, ghi_chu: "LUOT_CHAY_BI_NGAT" });
    return;
  }
  Object.assign(job, { st: r.trang_thai, usd: job.usd + (Number(r.usd) || 0), ghi_chu: String(r.ly_do || ""), dem: r.dem, khong_ro: r.khong_ro });
}
// TRANG_THAI.json: sau mỗi bước có việc, và ít nhất mỗi giờ. Không chữ chép lời, không ID Drive.
function aonPhieuStatus_(root, so, did) {
  const file = aonPhieuOne_(root.getFilesByName("TRANG_THAI.json"));
  if (file && !did) {
    let last = 0;
    try { last = Date.parse(JSON.parse(file.getBlob().getDataAsString("UTF-8")).luc_utc); } catch (e) {}
    if (Date.now() - last < 3600000) return;
  }
  const viec = Object.keys(so.viec).map(id => so.viec[id]).map(j => ({ job_id: j.job_id, loai: j.loai, talk: j.talk, trang_thai: j.st,
    ghi_chu: j.ghi_chu, max_usd: j.max_usd, usd: j.usd, dem: j.dem, doan_khong_ro: j.khong_ro }));
  const refused = Object.keys(so.thay).map(k => so.thay[k]).filter(x => x.ly).sort((a, b) => a.luc < b.luc ? 1 : -1).slice(0, 5);
  const text = JSON.stringify({ luc_utc: new Date().toISOString(), phien_ban: "2.0", viec: viec, usd_thang: aonPhieuMonth_(so),
    tran_usd_thang: aonPhieuCfg.MAX_USD_THANG, tu_choi_gan_day: refused }, null, 1);
  if (file) file.setContent(text); else root.createFile("TRANG_THAI.json", text, MimeType.PLAIN_TEXT);
}
