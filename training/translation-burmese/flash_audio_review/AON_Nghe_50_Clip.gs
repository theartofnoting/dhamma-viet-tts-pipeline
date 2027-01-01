// AON: nghe thử 50 đoạn ngắn bằng Gemini Batch (nửa giá). Dán thành MỘT tệp mới trong dự án Apps Script đã có aonTextKey_ và aonTextSha_.
// Chạy aonNgheXemTruoc (miễn phí), rồi bấm aonNgheChay MỘT lần: lịch aonNgheTheoDoi (5 phút) tự làm tiếp.
// aonNgheDung chỉ tắt lịch của tệp này. Đợt đã gửi không bao giờ gửi lại. Không xóa tệp nào.
var aonNgheCfg = {
  TALK: "0.000",                // mã bài
  AUDIO_ID: "DAN_ID_FILE_MP3",  // ID file MP3 trên Drive
  FOLDER_ID: "DAN_ID_THU_MUC",  // ID thư mục riêng tư để lưu kết quả
  AUDIO_BYTES: 0,               // dung lượng file MP3 (byte), để chắc đúng file
  USE_FRACTION: 0.75,           // chỉ được đọc phần đầu này của file
  CLIPS: 50, CLIP_SECONDS: 20, MODEL: "gemini-3.1-flash-lite",
  MAX_USD: 0.10, IN_USD: 0.25, OUT_USD: 0.75, MAX_OUTPUT: 2048  // giá Batch; tự hạ còn 1024 nếu vượt trần
};
var aonNghePartMax = 9000000;
var aonNghePayloadMax = 19000000;
var aonNgheTimeMs = 270000;
var aonNgheInstruction = "The audio is Burmese. Write down exactly the Burmese you hear; mark unclear parts [?]; do not translate " +
  "or correct; count repeated Sadhu only if clearly heard. Set unclear to true if any part is unclear. " +
  "Return JSON only and echo error_id and clip_sha256 unchanged.";
var aonNgheSchema = { type: "object", additionalProperties: false,
  properties: { error_id: { type: "string" }, clip_sha256: { type: "string" }, heard: { type: "string" }, unclear: { type: "boolean" } },
  required: ["error_id", "clip_sha256", "heard", "unclear"] };

function aonNgheXemTruoc() {
  const clips = aonNgheClips_(aonNgheScan_(aonNgheReader_(), null, {}, Infinity));
  const seconds = clips.reduce((s, c) => s + c.t1 - c.t0, 0);
  const output = aonNgheOutput_(clips, 0);
  const usd = clips.reduce((s, c) => s + aonNgheWorst_(c, output || 1024), 0);
  Logger.log("XEM TRƯỚC (không tốn tiền): " + clips.length + " đoạn, " + Math.round(seconds) + " giây audio, tối đa " +
    usd.toFixed(4) + " USD (trần " + aonNgheCfg.MAX_USD + " USD), MAX_OUTPUT " + (output || "VƯỢT TRẦN, sẽ không gửi") + ".");
}

function aonNgheChay() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) throw Error("AON_NGHE_DANG_CHAY");
  try {
    if (!aonNgheTriggers_().length) ScriptApp.newTrigger("aonNgheTheoDoi").timeBased().everyMinutes(5).create();
    aonNgheStep_();
  } finally { lock.releaseLock(); }
}

function aonNgheTheoDoi() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(5000)) return;
  try { aonNgheStep_(); } finally { lock.releaseLock(); }
}

function aonNgheDung() {
  aonNgheStopTrigger_();
  Logger.log("Đã tắt lịch theo dõi. Không gửi gì thêm.");
}

function aonNgheTriggers_() {
  return ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === "aonNgheTheoDoi");
}

function aonNgheStopTrigger_() {
  aonNgheTriggers_().forEach(t => ScriptApp.deleteTrigger(t));
}

// Một bước: chuẩn bị, hoặc hỏi thăm đợt đang chạy, hoặc gửi đợt kế.
function aonNgheStep_() {
  const began = Date.now(), folder = aonNgheFolder_(), name = aonNgheCfg.TALK + "_gemini_50_clip.json";
  let state = aonNgheLoad_(folder, name);
  if (state && (state.audio_bytes !== aonNgheCfg.AUDIO_BYTES || state.config.TALK !== aonNgheCfg.TALK)) throw Error("AON_NGHE_KET_QUA_CUA_FILE_KHAC");
  const prepared = !state;
  if (!state) state = aonNghePrepare_(folder, began);
  if (!state) { Logger.log("Đang chuẩn bị, lịch theo dõi sẽ làm tiếp."); return; }
  const save = () => aonNgheStore_(folder, name, state);
  if (prepared) save();
  const batch = state.batches[state.batches.length - 1];
  if (batch && (batch.status === "STARTED" || batch.status === "ACCEPTED")) {
    aonNghePoll_(state, batch, save);
    if (batch.status !== "DONE" && batch.status !== "FAILED") return;
  }
  const pending = state.clips.filter(c => !c.status);
  if (!state.stopped && pending.length && aonNgheTooManyInvalid_(state.clips)) state.stopped = "quá nhiều câu trả lời không hợp lệ";
  if (state.stopped || !pending.length) { aonNgheFinish_(state, save); return; }
  if (prepared && Date.now() - began > aonNgheTimeMs) return;
  aonNgheSubmit_(state, pending, save);
  if (state.stopped) aonNgheFinish_(state, save);
}

// Quét MP3 và lưu các phần; gần hết giờ thì lưu chỗ đang dở và trả null.
function aonNghePrepare_(folder, began) {
  const progress = aonNgheCfg.TALK + "_chuan_bi.json";
  const saved = aonNgheLoad_(folder, progress) || { audio_bytes: aonNgheCfg.AUDIO_BYTES, parts: [] };
  if (saved.audio_bytes !== aonNgheCfg.AUDIO_BYTES) throw Error("AON_NGHE_KET_QUA_CUA_FILE_KHAC");
  const scan = aonNgheScan_(aonNgheReader_(), (bytes, b0) => saved.parts.push(aonNghePart_(folder, saved.parts.length + 1, bytes, b0)),
    saved, began + aonNgheTimeMs);
  if (!scan.done) { aonNgheStore_(folder, progress, saved); return null; }
  const config = {};
  Object.keys(aonNgheCfg).filter(k => !/_ID$/.test(k)).forEach(k => config[k] = aonNgheCfg[k]);
  return { config: config, audio_bytes: aonNgheCfg.AUDIO_BYTES, vbr: scan.vbr, sample_rate: scan.rate, parts: saved.parts,
    clips: aonNgheClips_(scan), batches: [], max_output: 0, stopped: "" };
}

// MAX_OUTPUT dùng được: theo cấu hình, hạ còn 1024 nếu trường hợp xấu nhất của mọi đoạn chưa gửi vượt trần; 0 nếu vẫn vượt.
function aonNgheOutput_(pending, reserved) {
  const fits = n => reserved + pending.reduce((s, c) => s + aonNgheWorst_(c, n), 0) <= aonNgheCfg.MAX_USD;
  return [aonNgheCfg.MAX_OUTPUT, 1024].filter(fits)[0] || 0;
}

function aonNgheSubmit_(state, pending, save) {
  const read = aonNgheReader_();
  const reserved = state.batches.reduce((s, b) => s + b.reserved_usd, 0);
  const output = aonNgheOutput_(pending, reserved);
  if (!output) { state.stopped = "vượt trần tiền " + aonNgheCfg.MAX_USD + " USD"; return; }
  if (output !== aonNgheCfg.MAX_OUTPUT) Logger.log("Hạ MAX_OUTPUT còn " + output + " để không vượt trần tiền.");
  const requests = [], group = [];
  let size = 500;
  for (const c of pending.slice(0, state.batches.length ? pending.length : 3)) {
    const item = aonNgheRequest_(c, read(c.b0, c.b1), output);
    size += JSON.stringify(item).length + 1;
    if (size > aonNghePayloadMax) break;
    requests.push(item);
    group.push(c);
  }
  if (!group.length) throw Error("AON_NGHE_MOT_DOAN_QUA_LON");
  const marker = "aon-nghe-" + aonTextSha_(Utilities.newBlob(aonNgheCfg.TALK + group.map(c => c.id + c.sha256).join()).getBytes()).slice(0, 32);
  const batch = { marker: marker, ids: group.map(c => c.id), status: "STARTED", submitted_utc: new Date().toISOString(),
    reserved_usd: group.reduce((s, c) => s + aonNgheWorst_(c, output), 0) };
  const key = aonTextKey_();
  const existing = aonNgheFind_(key, marker);  // đã có trên máy chủ thì chỉ theo dõi, không gửi
  state.max_output = output;
  state.batches.push(batch);
  group.forEach(c => { c.status = "STARTED"; c.called_utc = batch.submitted_utc; c.usd = c.reserved_usd = aonNgheWorst_(c, output); });
  save();  // ghi TRƯỚC khi gửi
  try {
    const op = existing || aonNgheApi_(key, "models/" + aonNgheCfg.MODEL + ":batchGenerateContent",
      { batch: { displayName: marker, inputConfig: { requests: { requests: requests } } } });
    if (!/^batches\/[A-Za-z0-9_.-]+$/.test(op.name || "")) throw Error("AON_NGHE_KHONG_CO_TEN_DOT");
    batch.name = op.name;
    batch.status = "ACCEPTED";
    Logger.log("Đã gửi đợt " + state.batches.length + ": " + group.length + " đoạn.");
  } catch (e) {
    const code = (/^AON_NGHE_HTTP_(4\d\d)$/.exec(e.message) || [])[1];
    if (code) {
      batch.status = "REJECTED";
      group.forEach(c => { aonNgheHold_(c, "LOI_MAY_CHU"); c.http = Number(code); });
      state.stopped = "máy chủ từ chối (HTTP " + code + ")";
    } else Logger.log("Chưa rõ đợt đã gửi được chưa: sẽ tìm theo mã đánh dấu, KHÔNG gửi lại.");
  }
  save();
}

function aonNghePoll_(state, batch, save) {
  const key = aonTextKey_();
  if (!batch.name) {
    const found = aonNgheFind_(key, batch.marker);
    if (found) batch.name = found.name;
  }
  let op = null;
  if (batch.name) {
    op = aonNgheApi_(key, batch.name);
    if (op.name !== batch.name || ((op.metadata && op.metadata.displayName) || op.displayName) !== batch.marker) throw Error("AON_NGHE_SAI_DOT");
    batch.status = "ACCEPTED";
    batch.provider_state = (op.metadata && op.metadata.state) || op.state || "UNKNOWN";
  }
  if (op && /(BATCH|JOB)_STATE_SUCCEEDED/.test(batch.provider_state)) aonNgheCollect_(state, batch, op);
  else if (op && (/(BATCH|JOB)_STATE_(FAILED|CANCELLED|EXPIRED)/.test(batch.provider_state) || op.error)) {
    batch.status = "FAILED";
    state.clips.filter(c => c.status === "STARTED").forEach(c => aonNgheHold_(c, "LOI_MAY_CHU"));
    state.stopped = "đợt gửi thất bại ở máy chủ";
  } else if (Date.now() - Date.parse(batch.submitted_utc) > 86400000) {
    aonNgheStopTrigger_();
    Logger.log("Quá 24 giờ chưa xong: đã tắt lịch. Bấm aonNgheChay để hỏi thăm lại.");
  } else Logger.log("Đang chờ đợt " + state.batches.length + " (" + (batch.provider_state || "chưa thấy trên máy chủ") + ").");
  save();
}

function aonNgheCollect_(state, batch, op) {
  const out = (op.response && (op.response.output || op.response)) || op.dest || {};
  const inline = out.inlinedResponses || [];
  const rows = Array.isArray(inline) ? inline : inline.inlinedResponses || [];
  if (rows.length !== batch.ids.length) throw Error("AON_NGHE_SO_CAU_TRA_LOI_KHONG_KHOP");
  batch.ids.forEach((id, i) => {
    const row = rows.filter(r => r.metadata && r.metadata.key === id)[0] || rows[i];
    const clip = state.clips.filter(c => c.id === id)[0];
    if (row.error || !row.response) return aonNgheHold_(clip, "LOI_MAY_CHU");
    try { aonNgheAnswer_(clip, row.response, !!(row.metadata && row.metadata.key && row.metadata.key !== id)); }
    catch (e) { aonNgheHold_(clip, "JSON_HONG"); }
  });
  batch.status = "DONE";
}

function aonNgheFinish_(state, save) {
  save();
  aonNgheStopTrigger_();
  const count = s => state.clips.filter(c => c.status === s).length;
  Logger.log((state.stopped ? "DỪNG: " + state.stopped + ". " : "") + "Xong " + count("COMPLETE") + "/" + state.clips.length +
    " đoạn; giữ lại " + (count("HOLD") + count("STARTED")) + "; chưa gửi " + state.clips.filter(c => !c.status).length +
    "; chi phí ước tính " + state.clips.reduce((s, c) => s + (c.usd || 0), 0).toFixed(4) + " USD.");
  const reasons = {};
  state.clips.forEach(c => { if (c.hold_reason) reasons[c.hold_reason] = (reasons[c.hold_reason] || 0) + 1; });
  if (Object.keys(reasons).length) Logger.log("Lý do giữ lại: " + Object.keys(reasons).map(r => r + " " + reasons[r]).join(", ") + ".");
}

// Cùng độ chặt như aonTextApi_ của dự án, cho đúng một model này.
function aonNgheApi_(key, path, body) {
  if (aonNgheCfg.MODEL !== "gemini-3.1-flash-lite" ||
      !/^(models\/gemini-3\.1-flash-lite:batchGenerateContent|batches(?:\/[A-Za-z0-9_.-]+|\?[A-Za-z0-9%&=_.-]+)?)$/.test(path)) throw Error("AON_NGHE_BAD_API_PATH");
  const opt = { method: body === undefined ? "get" : "post", headers: { "x-goog-api-key": key }, contentType: "application/json",
    muteHttpExceptions: true, followRedirects: false };
  if (body !== undefined) opt.payload = JSON.stringify(body);
  const res = UrlFetchApp.fetch("https://generativelanguage.googleapis.com/v1beta/" + path, opt);
  const code = res.getResponseCode();
  if (code < 200 || code >= 300) throw Error("AON_NGHE_HTTP_" + code);
  return JSON.parse(res.getContentText());
}

function aonNgheFind_(key, marker) {
  let token = "", matches = [];
  for (let i = 0; i < 20; i++) {
    const page = aonNgheApi_(key, "batches?pageSize=100" + (token ? "&pageToken=" + encodeURIComponent(token) : ""));
    matches = matches.concat((page.operations || page.batches || []).filter(x => ((x.metadata && x.metadata.displayName) || x.displayName) === marker));
    token = page.nextPageToken || "";
    if (!token) break;
  }
  if (token || matches.length > 1) throw Error("AON_NGHE_DANH_SACH_DOT_KHONG_RO");
  return matches[0] || null;
}

function aonNgheLoad_(folder, name) {
  const found = folder.getFilesByName(name);
  return found.hasNext() ? JSON.parse(found.next().getBlob().getDataAsString("UTF-8")) : null;
}

// Chỉ ghi lại đúng hai tệp JSON do chính tệp này tạo trong thư mục con.
function aonNgheStore_(folder, name, value) {
  const found = folder.getFilesByName(name);
  if (found.hasNext()) found.next().setContent(JSON.stringify(value));
  else folder.createFile(name, JSON.stringify(value), MimeType.PLAIN_TEXT);
}

// 2 trong 3 câu đầu không hợp lệ, hoặc về sau quá 20%.
function aonNgheTooManyInvalid_(clips) {
  const answered = clips.filter(c => c.status === "COMPLETE" || (c.status === "HOLD" && !c.http));
  const bad = answered.filter(c => c.status === "HOLD").length;
  return answered.length <= 3 ? bad >= 2 : bad > 0.2 * answered.length;
}

function aonNghePrompt_(id, sha) {
  return aonNgheInstruction + "\n" + JSON.stringify({ clip_sha256: sha, error_id: id });
}

function aonNgheWorst_(c, output) {
  const text = aonNghePrompt_("C000", "0".repeat(64)).length;
  const tokens = Math.ceil((32 * (c.t1 - c.t0) + text / 2) * 1.15) + 500;
  return (tokens * aonNgheCfg.IN_USD + output * aonNgheCfg.OUT_USD) / 1e6;
}

function aonNgheRequest_(clip, bytes, output) {
  clip.sha256 = aonTextSha_(bytes);
  return { metadata: { key: clip.id }, request: { contents: [{ role: "user", parts: [
      { inlineData: { mimeType: "audio/mpeg", data: Utilities.base64Encode(bytes) } },
      { text: aonNghePrompt_(clip.id, clip.sha256) }] }],
    generationConfig: { maxOutputTokens: output, thinkingConfig: { thinkingLevel: "LOW" },
      responseMimeType: "application/json", responseJsonSchema: aonNgheSchema } } };
}

// Câu không hợp lệ vẫn giữ nguyên chữ đã trả tiền (raw_text) cùng lý do; trạng thái HOLD, không sửa.
function aonNgheAnswer_(clip, response, wrongKey) {
  const u = response.usageMetadata || {};
  if (typeof u.promptTokenCount === "number") {
    clip.tokens = { prompt: u.promptTokenCount, output: u.candidatesTokenCount || 0, thinking: u.thoughtsTokenCount || 0 };
    clip.usd = (clip.tokens.prompt * aonNgheCfg.IN_USD + (clip.tokens.output + clip.tokens.thinking) * aonNgheCfg.OUT_USD) / 1e6;
  }
  const c = response.candidates || [], first = c[0] || {};
  const text = ((first.content || {}).parts || []).filter(p => !p.thought).map(p => p.text || "").join("");
  const hold = reason => aonNgheHold_(clip, reason, text, first.finishReason);
  if (wrongKey) return hold("ECHO_SAI");
  if (c.length !== 1 || first.finishReason !== "STOP") return hold("CHUA_TRON");
  let x;
  try { x = JSON.parse(text); } catch (e) { return hold("JSON_HONG"); }
  if (!x || Object.keys(x).sort().join() !== "clip_sha256,error_id,heard,unclear" || x.error_id !== clip.id ||
      x.clip_sha256 !== clip.sha256 || typeof x.heard !== "string" || typeof x.unclear !== "boolean") return hold("ECHO_SAI");
  Object.assign(clip, { heard: x.heard, unclear: x.unclear, status: "COMPLETE" });
}

function aonNgheHold_(clip, reason, text, finish) {
  Object.assign(clip, { status: "HOLD", hold_reason: reason, raw_text: text || "", finish_reason: finish || "" });
}

// Trả về read(b0, b1). Không bao giờ hỏi xin byte nào sau phần được phép.
function aonNgheReader_() {
  const cfg = aonNgheCfg;
  const file = DriveApp.getFileById(cfg.AUDIO_ID);
  if (file.getSize() !== cfg.AUDIO_BYTES) throw Error("AON_NGHE_SAI_DUNG_LUONG_FILE");
  if (!/^audio\/(mpeg|mp3)$/.test(file.getMimeType())) throw Error("AON_NGHE_KHONG_PHAI_MP3");
  const limit = Math.floor(cfg.AUDIO_BYTES * cfg.USE_FRACTION);
  let whole = null;
  const read = (b0, b1) => {
    if (!(0 <= b0 && b0 < b1 && b1 <= limit)) throw Error("AON_NGHE_NGOAI_PHAN_DUOC_PHEP");
    if (!whole) {
      const res = UrlFetchApp.fetch("https://www.googleapis.com/drive/v3/files/" + cfg.AUDIO_ID + "?alt=media&supportsAllDrives=true", {
        headers: { Authorization: "Bearer " + ScriptApp.getOAuthToken(), Range: "bytes=" + b0 + "-" + (b1 - 1) }, muteHttpExceptions: true });
      if (res.getResponseCode() === 206) return res.getContent();
      if (res.getResponseCode() === 200) return res.getContent().slice(b0, b1);
      whole = file.getBlob().getBytes().slice(0, limit);
    }
    return whole.slice(b0, b1);
  };
  read.limit = limit;
  return read;
}

function aonNgheHeader_(d, p) {
  if (p + 4 > d.length || (d[p] & 255) !== 255 || (d[p + 1] & 224) !== 224) return null;
  const version = (d[p + 1] >> 3) & 3, layer = (d[p + 1] >> 1) & 3, br = (d[p + 2] >> 4) & 15, sr = (d[p + 2] >> 2) & 3;
  if (version === 1 || layer !== 1 || br === 0 || br === 15 || sr === 3) return null;
  const v1 = version === 3;
  const kbps = (v1 ? [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
    : [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160])[br];
  const rate = [44100, 48000, 32000][sr] / (v1 ? 1 : version === 2 ? 2 : 4);
  const samples = v1 ? 1152 : 576;
  return { len: Math.floor(samples / 8 * kbps * 1000 / rate) + ((d[p + 2] >> 1) & 1), kbps: kbps, rate: rate, samples: samples,
    side: v1 ? (((d[p + 3] >> 6) & 3) === 3 ? 17 : 32) : (((d[p + 3] >> 6) & 3) === 3 ? 9 : 17) };
}

// Đọc từng khối tối đa 9 MB, mỗi khối cắt đúng ranh giới khung MP3; onPart nhận từng khối.
// saved giữ chỗ đang dở (off, synced, first, kbps, scan) để lượt sau làm tiếp.
function aonNgheScan_(read, onPart, saved, deadline) {
  const scan = saved.scan || { starts: [], end: 0, rate: 0, samples: 0, vbr: false, done: false };
  let off = saved.off || 0, synced = !!saved.synced, first = saved.first !== false, kbps = saved.kbps || 0;
  while (off < read.limit && !scan.done) {
    const d = read(off, Math.min(off + aonNghePartMax, read.limit));
    let p = 0;
    if (off === 0 && d[0] === 73 && d[1] === 68 && d[2] === 51) {
      p = 10 + ((d[6] & 127) << 21) + ((d[7] & 127) << 14) + ((d[8] & 127) << 7) + (d[9] & 127) + ((d[5] & 16) ? 10 : 0);
      if (p >= d.length) throw Error("AON_NGHE_ID3_QUA_LON");
    }
    while (p + 4 <= d.length) {
      const h = aonNgheHeader_(d, p);
      if (h && p + h.len <= d.length && (synced || aonNgheHeader_(d, p + h.len))) {
        let tag = "";
        if (first) {
          const at = i => String.fromCharCode(d[p + i] & 255, d[p + i + 1] & 255, d[p + i + 2] & 255, d[p + i + 3] & 255);
          tag = at(4 + h.side) === "Xing" || at(4 + h.side) === "Info" ? at(4 + h.side) : at(36) === "VBRI" ? "VBRI" : "";
          scan.rate = h.rate; scan.samples = h.samples; first = false;
        }
        if (tag) scan.vbr = tag !== "Info";
        else { scan.starts.push(off + p); scan.end = off + p + h.len; if (kbps && kbps !== h.kbps) scan.vbr = true; kbps = h.kbps; }
        synced = true;
        p += h.len;
      } else if (h && synced && p + h.len > d.length) {
        break;
      } else {
        synced = false;
        p++;
      }
    }
    if (!p) break;
    if (onPart) onPart(d.slice(0, p), off);
    if (off + d.length >= read.limit) break;
    off += p;
    Object.assign(saved, { off: off, synced: synced, first: first, kbps: kbps, scan: scan });
    if (Date.now() > deadline) return scan;
  }
  scan.done = true;
  if (!scan.starts.length) throw Error("AON_NGHE_KHONG_THAY_KHUNG_MP3");
  return scan;
}

// Các đoạn cách đều, cắt đúng ranh giới khung; giờ tính theo số khung.
function aonNgheClips_(scan) {
  const total = scan.starts.length, frame = scan.samples / scan.rate;
  const per = Math.max(1, Math.round(aonNgheCfg.CLIP_SECONDS / frame));
  const n = Math.min(aonNgheCfg.CLIPS, Math.floor(total / per));
  const step = n > 1 ? (total - per) / (n - 1) : 0;
  return Array.from({ length: n }, (_, i) => {
    const a = Math.floor(i * step), b = a + per;
    return { id: "C" + String(i + 1).padStart(3, "0"), b0: scan.starts[a], b1: b < total ? scan.starts[b] : scan.end,
      t0: Math.round(a * frame * 1000) / 1000, t1: Math.round(b * frame * 1000) / 1000, approx: scan.vbr, status: "" };
  });
}

function aonNgheFolder_() {
  const parent = DriveApp.getFolderById(aonNgheCfg.FOLDER_ID), name = aonNgheCfg.TALK + "_nghe_thu_RIENG_TU";
  const found = parent.getFoldersByName(name);
  return found.hasNext() ? found.next() : parent.createFolder(name);
}

// Không xóa, không ghi đè: tên đã có mà khác nội dung thì lưu sang tên kế (_b2, _b3…) và ghi lại tên đó.
function aonNghePart_(folder, number, bytes, b0) {
  const base = aonNgheCfg.TALK + "_phan_" + number, sha = aonTextSha_(bytes);
  for (let i = 1; ; i++) {
    const name = base + (i > 1 ? "_b" + i : "") + ".mp3";
    const found = folder.getFilesByName(name);
    let taken = false;
    while (found.hasNext()) {
      taken = true;
      if (aonTextSha_(found.next().getBlob().getBytes()) === sha) return { name: name, b0: b0, b1: b0 + bytes.length, sha256: sha };
    }
    if (!taken) {
      folder.createFile(Utilities.newBlob(bytes, "audio/mpeg", name));
      return { name: name, b0: b0, b1: b0 + bytes.length, sha256: sha };
    }
  }
}
