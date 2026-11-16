(() => {
  "use strict";

  const MAX_RECORDING_MS = 295000;
  const ISSUE_MAP = {
    WATER: "NO_WATER", LIFT: "LIFT_NOT_WORKING", ELECTRICAL: "ELECTRICAL_ISSUE",
    PLUMBING: "PLUMBING_ISSUE", CLEANLINESS: "CLEANLINESS_ISSUE", SECURITY: "SECURITY_ISSUE",
  };
  const byId = (id) => document.getElementById(id);
  const state = { draft: null, recorder: null, stream: null, chunks: [], recordingUrl: null, recordedBlob: null, timer: null, startedAt: null, busy: false, confirmed: false };

  function setMessage(id, text, isError = false) {
    const target = byId(id);
    target.textContent = text;
    target.className = `message ${isError ? "error" : "ok"}`;
  }

  async function api(url, options = {}) {
    const response = await fetch(url, options);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || "We could not complete that request. Please try again.");
    return payload;
  }

  function selectedMode() { return document.querySelector("input[name=mode]:checked").value; }
  function isManualEnglishNeeded() {
    const language = byId("language").value;
    return language === "other" || (language !== "english" && byId("input-style").value !== "native_script");
  }
  function updateLanguageHelp() {
    const language = byId("language").value;
    const style = byId("input-style").value;
    let text = "English can be reviewed directly. Native-script versions of the listed Indian languages can be prepared as an English draft locally. You will check it before registration.";
    if (language === "other") text = "Other languages are not configured for local translation. Please provide a resident-reviewed English description; your original text stays visible for review.";
    else if (language !== "english" && style !== "native_script") text = "Romanized and code-mixed input is not treated as reliably translatable. Please provide a resident-reviewed English description.";
    byId("language-help").textContent = text;
    byId("manual-english-wrap").hidden = !isManualEnglishNeeded();
  }
  function updateDetails() {
    byId("other-block-wrap").hidden = byId("block-choice").value !== "other";
    byId("other-issue-wrap").hidden = byId("category-choice").value !== "OTHER";
  }
  function updateUrgency() {
    const urgent = byId("urgent").checked;
    byId("urgent-help").hidden = !urgent;
    byId("typed-submit").disabled = urgent || state.busy || Boolean(state.draft);
    byId("start-recording").disabled = urgent || state.busy;
  }
  function setMode() {
    const voice = selectedMode() === "voice";
    byId("typed-area").hidden = voice;
    byId("voice-area").hidden = !voice;
    byId("type-instead").hidden = !voice;
    if (!voice) cleanupRecording(false);
    updateUrgency();
  }
  function blockValue() { return byId("block-choice").value === "other" ? byId("other-block").value.trim() : byId("block-choice").value; }
  function issueValue() { return byId("category-choice").value === "OTHER" ? byId("other-issue").value.trim() : ISSUE_MAP[byId("category-choice").value]; }
  function formError() {
    if (!blockValue()) return "Choose a block/location or enter the other location.";
    if (!byId("category-choice").value) return "Choose an issue category.";
    if (!issueValue()) return "Briefly confirm what the other issue is.";
    return null;
  }
  function metadata() {
    return { block: blockValue(), category: byId("category-choice").value, issue: issueValue(), language: byId("language").value, input_style: byId("input-style").value };
  }
  function intakePayload() {
    const payload = { ...metadata(), text: byId("source-text").value.trim(), urgent: false };
    const manual = byId("manual-english").value.trim();
    if (manual) payload.manual_english_description = manual;
    return payload;
  }
  function formatTime(ms) { const seconds = Math.floor(ms / 1000); return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`; }
  function setRecordingStatus(text, recording = false) { const target = byId("recording-status"); target.textContent = text; target.classList.toggle("is-recording", recording); }
  function stopTimer() { if (state.timer) window.clearInterval(state.timer); state.timer = null; }
  function updateTimer() { if (state.startedAt) byId("recording-timer").textContent = formatTime(Date.now() - state.startedAt); }
  function stopTracks() { if (state.stream) state.stream.getTracks().forEach((track) => track.stop()); state.stream = null; }
  function cleanupRecording(clearReview = true) {
    stopTimer(); stopTracks();
    if (state.recordingUrl) URL.revokeObjectURL(state.recordingUrl);
    state.recordingUrl = null; state.recordedBlob = null; state.chunks = []; state.recorder = null; state.startedAt = null;
    if (clearReview) { byId("recording-review").hidden = true; byId("recording-playback").removeAttribute("src"); byId("recording-timer").textContent = "00:00"; setRecordingStatus("Ready to record"); }
  }
  function supportedRecordingMime() {
    if (!window.MediaRecorder) return null;
    return ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/ogg"].find((type) => MediaRecorder.isTypeSupported(type)) || null;
  }
  async function startRecording() {
    const error = formError();
    if (error) { setMessage("intake-message", error, true); return; }
    if (byId("urgent").checked) { updateUrgency(); return; }
    const mimeType = supportedRecordingMime();
    if (!navigator.mediaDevices?.getUserMedia || !mimeType) {
      setRecordingStatus("Recording is not supported in this browser.");
      setMessage("intake-message", "Your browser cannot make a compatible local recording. Please type your complaint instead.", true);
      return;
    }
    cleanupRecording();
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      state.recorder = new MediaRecorder(state.stream, { mimeType });
      state.recorder.ondataavailable = (event) => { if (event.data.size) state.chunks.push(event.data); };
      state.recorder.onerror = () => { setMessage("intake-message", "Recording stopped unexpectedly. Please retry or type your complaint.", true); cleanupRecording(); };
      state.recorder.onstop = () => {
        stopTimer(); stopTracks();
        state.recordedBlob = new Blob(state.chunks, { type: state.recorder.mimeType || mimeType });
        if (!state.recordedBlob.size) { setMessage("intake-message", "No audio was captured. Please retry or type your complaint.", true); cleanupRecording(); return; }
        state.recordingUrl = URL.createObjectURL(state.recordedBlob);
        byId("recording-playback").src = state.recordingUrl;
        byId("recording-review").hidden = false;
        byId("start-recording").disabled = false;
        byId("stop-recording").disabled = true;
        setRecordingStatus("Recording ready for review");
      };
      state.startedAt = Date.now(); state.recorder.start(1000); state.timer = window.setInterval(updateTimer, 250);
      window.setTimeout(() => { if (state.recorder?.state === "recording") { setMessage("intake-message", "Recording reached the local time limit and was stopped. Review it, then use it or retry.", true); stopRecording(); } }, MAX_RECORDING_MS);
      byId("start-recording").disabled = true; byId("stop-recording").disabled = false;
      setRecordingStatus("Recording… tap Stop when you finish", true);
      setMessage("intake-message", "Recording in progress. Nothing has been registered.");
    } catch (error) {
      stopTracks();
      const denied = error?.name === "NotAllowedError" || error?.name === "SecurityError";
      setRecordingStatus(denied ? "Microphone permission was not granted" : "Microphone is unavailable");
      setMessage("intake-message", denied ? "Microphone access was not granted. You can allow it in browser settings or type your complaint instead." : "We could not access a microphone. Please check it or type your complaint instead.", true);
    }
  }
  function stopRecording() { if (state.recorder?.state === "recording") state.recorder.stop(); }
  async function useRecording() {
    const error = formError();
    if (error) { setMessage("intake-message", error, true); return; }
    if (!state.recordedBlob) { setMessage("intake-message", "Record and review a message first.", true); return; }
    state.busy = true; updateUrgency(); byId("use-recording").disabled = true;
    setMessage("intake-message", "Transcribing your recording locally. This may take a little longer the first time…");
    try {
      const params = new URLSearchParams({ ...metadata(), urgent: "false" });
      const preview = await api(`/complaint-intake/voice?${params.toString()}`, { method: "POST", headers: { "Content-Type": state.recordedBlob.type }, body: state.recordedBlob });
      byId("source-text").value = preview.transcript;
      document.querySelector("input[name=mode][value=typed]").checked = true;
      setMode();
      setMessage("intake-message", "Transcript ready. Please read and correct it, then continue to English review. It is not registered.");
      byId("source-text").focus();
    } catch (error) {
      setMessage("intake-message", `${error.message} Please retry the recording or type your complaint instead.`, true);
    } finally { state.busy = false; byId("use-recording").disabled = false; updateUrgency(); }
  }
  function showDraft(draft) {
    state.draft = draft;
    byId("review-card").hidden = false;
    byId("review-original").value = draft.original_text || "";
    byId("review-description").value = draft.english_draft || draft.description || "";
    byId("review-location").textContent = draft.block || "—";
    byId("review-category").textContent = byId("category-choice").selectedOptions[0]?.textContent || draft.category || "—";
    updateUrgency();
    setMessage("review-message", "Draft ready for your review. Saving changes does not register it.");
    byId("review-card").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  async function submitTyped(event) {
    event.preventDefault();
    if (state.draft) { setMessage("intake-message", "Your draft is already ready below. Review it before registering.", true); return; }
    const error = formError();
    if (error) { setMessage("intake-message", error, true); return; }
    if (byId("urgent").checked) { updateUrgency(); return; }
    if (!byId("source-text").value.trim()) { setMessage("intake-message", "Please describe the issue before continuing.", true); byId("source-text").focus(); return; }
    state.busy = true; updateUrgency();
    setMessage("intake-message", "Preparing an English review draft locally. Translation may take a moment the first time…");
    try {
      const draft = await api("/complaint-intake/typed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(intakePayload()) });
      if (!draft.draft_id) {
        byId("manual-english-wrap").hidden = false;
        setMessage("intake-message", `${draft.translation_error || "A resident-reviewed English description is needed."} Nothing has been registered.`, true);
        byId("manual-english").focus();
        return;
      }
      setMessage("intake-message", "English draft created. It is not a registered complaint.");
      showDraft(draft);
    } catch (error) { setMessage("intake-message", error.message, true); }
    finally { state.busy = false; updateUrgency(); }
  }
  function updatedDraftPayload() {
    return { block: state.draft.block, category: state.draft.category, issue: state.draft.issue, owner: "MAINTENANCE_TEAM", source_text: byId("review-original").value.trim(), source_language: byId("language").value, description: byId("review-description").value.trim(), urgent: false };
  }
  async function saveDraft(event) {
    if (event) event.preventDefault();
    if (!state.draft) return null;
    const payload = updatedDraftPayload();
    if (!payload.source_text || !payload.description) throw new Error("Please complete both the original text and English description.");
    const saved = await api(`/complaint-drafts/${state.draft.draft_id}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    state.draft = saved;
    byId("review-original").value = saved.original_text || "";
    byId("review-description").value = saved.english_draft || saved.description || "";
    setMessage("review-message", "Draft changes saved. It is still not registered.");
    return saved;
  }
  async function confirmDraft() {
    if (!state.draft || state.confirmed) return;
    const button = byId("confirm-draft");
    button.disabled = true;
    try {
      await saveDraft();
      const complaint = await api(`/complaint-drafts/${state.draft.draft_id}/confirm`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirmed: true }) });
      state.confirmed = true;
      byId("confirmed-card").hidden = false;
      byId("confirmed-id").textContent = `#${complaint.complaint_id}`;
      byId("confirmed-summary").textContent = complaint.description;
      byId("confirmed-message").textContent = `Complaint #${complaint.complaint_id} has been registered with status ${complaint.status}.`;
      setMessage("review-message", "Complaint confirmed and registered.");
      byId("confirmed-card").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) { button.disabled = false; setMessage("review-message", error.message, true); }
  }
  async function trackComplaint(event) {
    event.preventDefault(); const result = byId("track-result"); const id = byId("track-id").value;
    result.className = "track-result"; result.textContent = "Looking up complaint…";
    try {
      const complaint = await api(`/complaints/${encodeURIComponent(id)}`);
      const details = document.createElement("div"); details.className = "track-details";
      [["Complaint", `#${complaint.complaint_id}`], ["Status", complaint.status], ["Location", complaint.block || complaint.location], ["Category", complaint.category], ["Description", complaint.description]].forEach(([label, value]) => {
        const line = document.createElement("p"); const title = document.createElement("strong");
        title.textContent = `${label}: `; line.append(title, document.createTextNode(value || "—")); details.append(line);
      });
      result.replaceChildren(details);
    } catch (error) { result.className = "track-result error"; result.textContent = error.message === "Complaint not found" ? "We could not find that complaint ID. Please check the number and try again." : error.message; }
  }
  function typeInstead() { document.querySelector("input[name=mode][value=typed]").checked = true; setMode(); byId("source-text").focus(); }
  function startMode(mode) { document.querySelector(`input[name=mode][value=${mode}]`).checked = true; setMode(); byId("report").scrollIntoView({ behavior: "smooth", block: "start" }); if (mode === "typed") byId("source-text").focus(); else byId("start-recording").focus(); }
  function trackConfirmed() { const id = byId("confirmed-id").textContent.replace("#", ""); byId("track-id").value = id; byId("track").scrollIntoView({ behavior: "smooth", block: "start" }); byId("track-id").focus(); }

  document.querySelectorAll("input[name=mode]").forEach((input) => input.addEventListener("change", setMode));
  document.querySelectorAll("[data-start-mode]").forEach((button) => button.addEventListener("click", () => startMode(button.dataset.startMode)));
  byId("language").addEventListener("change", updateLanguageHelp); byId("input-style").addEventListener("change", updateLanguageHelp);
  byId("block-choice").addEventListener("change", updateDetails); byId("category-choice").addEventListener("change", updateDetails); byId("urgent").addEventListener("change", updateUrgency);
  byId("intake-form").addEventListener("submit", submitTyped); byId("start-recording").addEventListener("click", startRecording); byId("stop-recording").addEventListener("click", stopRecording); byId("retry-recording").addEventListener("click", startRecording); byId("use-recording").addEventListener("click", useRecording); byId("type-instead").addEventListener("click", typeInstead);
  byId("draft-form").addEventListener("submit", async (event) => { try { await saveDraft(event); } catch (error) { setMessage("review-message", error.message, true); } }); byId("confirm-draft").addEventListener("click", confirmDraft); byId("track-form").addEventListener("submit", trackComplaint); byId("track-confirmed").addEventListener("click", trackConfirmed);
  window.addEventListener("pagehide", () => cleanupRecording(false));
  setMode(); updateLanguageHelp(); updateDetails(); updateUrgency();
})();
