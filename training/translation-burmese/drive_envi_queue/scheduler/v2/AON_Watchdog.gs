/**
 * AON private Drive watchdog. Does not start/keepalive consumer Colab, submit
 * model requests, or send email. Install only after owner confirms exact
 * private folder, Apps Script identity/scope, and schedule. Active coordinator
 * continues independently; wake marker is for transfer/restart by operator.
 */
function aonDecision_(h, nowMs, staleMs) {
  if (!h || !h.counts || !/^[a-f0-9]{64}$/.test(h.plan_sha256) ||
      !/^[a-f0-9]{64}$/.test(h.state_sha256) || !/^[a-f0-9]{64}$/.test(h.csv_sha256) ||
      !Number.isInteger(h.revision) || h.revision < 1) return "INVALID_HEARTBEAT";
  var updated = Date.parse(h.updated_utc);
  if (!Number.isFinite(updated) || updated > nowMs + 60000) return "INVALID_HEARTBEAT";
  var c=h.counts, required=["QUEUED","BATCH_SUBMITTED","INTENT","UNKNOWN_OUTCOME","UNKNOWN_USAGE","TIER_MISMATCH","SYNC_HOLD"];
  if(required.some(function(k){return !Number.isInteger(c[k]) || c[k]<0;}))return "INVALID_HEARTBEAT";
  var unresolved = ["UNKNOWN_OUTCOME","UNKNOWN_USAGE","TIER_MISMATCH","SYNC_HOLD"].some(function(k){return c[k]>0;});
  if (unresolved) return "RECONCILE_NO_REPLAY";
  if (c.INTENT>0) return nowMs-updated>staleMs ? "RECONCILE_NO_REPLAY" : "IN_FLIGHT_INTENT";
  if (nowMs-updated>staleMs && (c.QUEUED>0 || c.BATCH_SUBMITTED>0)) return "RUNTIME_STALE_RESUME_REQUIRED";
  if(c.BATCH_SUBMITTED>0) return "ACTIVE_BATCH_EXISTING_HANDLE_ONLY";
  if(c.QUEUED>0) return "ACTIVE_QUEUE";
  return "NO_PENDING";
}
function aonHex_(bytes) {
  return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256,bytes).map(function(x){return ("0"+((x+256)%256).toString(16)).slice(-2);}).join("");
}
function aonUniqueFile_(folder,name) {
  var it=folder.getFilesByName(name);
  if(!it.hasNext())throw Error("missing "+name);
  var f=it.next();if(it.hasNext())throw Error("ambiguous "+name);
  return f;
}
function aonWatchdog() {
  var lock=LockService.getScriptLock();if(!lock.tryLock(5000))return;
  try {
    var p=PropertiesService.getScriptProperties();
    var folderId=p.getProperty("AON_EXACT_PRIVATE_WATCH_FOLDER_ID"), plan=p.getProperty("AON_EXACT_PLAN_SHA256");
    if(!folderId||!/^[a-f0-9]{64}$/.test(plan)||p.getProperty("AON_OWNER_SCOPE_VERIFIED")!=="YES")
      throw Error("Owner/scope/plan must be verified before watchdog");
    var folder=DriveApp.getFolderById(folderId);
    var now=Date.now(), reason="", h=null, incidentKey="";
    try {
      h=JSON.parse(aonUniqueFile_(folder,"AON_HEARTBEAT_PRIVATE.json").getBlob().getDataAsString("UTF-8"));
      if(h.plan_sha256!==plan)throw Error("plan drift");
      var state=aonUniqueFile_(folder,"scheduler.json").getBlob().getBytes();
      var csv=aonUniqueFile_(folder,"AON_STATUS_PRIVATE.csv").getBlob().getBytes();
      if(aonHex_(state)!==h.state_sha256||aonHex_(csv)!==h.csv_sha256)throw Error("checkpoint not coherent");
      reason=aonDecision_(h,now,20*60*1000);
      incidentKey=h.state_sha256;
    } catch(e) {
      // Drive sync can transiently expose files out of order. Never dispatch.
      reason="CHECKPOINT_MISSING_OR_INCOHERENT";
      incidentKey=plan;
    }
    if(!["INVALID_HEARTBEAT","RECONCILE_NO_REPLAY","RUNTIME_STALE_RESUME_REQUIRED","CHECKPOINT_MISSING_OR_INCOHERENT"].includes(reason))return reason;
    // Dedup exact incident. Marker only; no personal data or secrets. Never delete markers here.
    var key=reason+"_"+incidentKey, name="AON_WAKE_"+key+".json";
    if(p.getProperty("AON_LAST_WAKE")===key)return reason;
    if(!folder.getFilesByName(name).hasNext()) {
      folder.createFile(name,JSON.stringify({schema:1,reason:reason,plan_sha256:plan,utc:new Date(now).toISOString(),state_sha256:h&&h.state_sha256||null,dispatch_authorized:false,action:"operator resume same authorized coordinator; reconcile intents first"}),MimeType.PLAIN_TEXT);
    }
    // Verify unique marker readback before committing dedupe.
    var wake=JSON.parse(aonUniqueFile_(folder,name).getBlob().getDataAsString("UTF-8"));
    if(wake.reason!==reason||wake.plan_sha256!==plan||wake.dispatch_authorized!==false)throw Error("wake marker mismatch");
    p.setProperty("AON_LAST_WAKE",key);
    return reason;
  } finally {lock.releaseLock();}
}
// Optional bounded installation; do NOT execute until exact existing script
// owner/scope verified. Does not delete any unrelated/current trigger.
function aonInstallWatchdogOnce() {
  var p=PropertiesService.getScriptProperties();
  if(p.getProperty("AON_OWNER_SCOPE_VERIFIED")!=="YES"||p.getProperty("AON_INSTALL_APPROVED")!=="YES")throw Error("explicit installation approval required");
  if(!p.getProperty("AON_EXACT_PRIVATE_WATCH_FOLDER_ID")||!/^[a-f0-9]{64}$/.test(p.getProperty("AON_EXACT_PLAN_SHA256")||""))throw Error("missing pinned private folder/plan");
  var triggers=ScriptApp.getProjectTriggers().filter(function(t){return t.getHandlerFunction()==="aonWatchdog";});
  if(triggers.length>1)throw Error("duplicate trigger, reconcile manually");
  if(triggers.length===0)ScriptApp.newTrigger("aonWatchdog").timeBased().everyMinutes(15).create();
  if(ScriptApp.getProjectTriggers().filter(function(t){return t.getHandlerFunction()==="aonWatchdog";}).length!==1)throw Error("trigger readback mismatch");
}
