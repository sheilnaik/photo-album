const setupView = document.querySelector("#setup-view");
const progressView = document.querySelector("#progress-view");
const resultsView = document.querySelector("#results-view");
const form = document.querySelector("#curator-form");
const folderInput = document.querySelector("#folder");
const targetInput = document.querySelector("#target");
const targetOutput = document.querySelector("#target-output");
const useAiInput = document.querySelector("#use-ai");
const formError = document.querySelector("#form-error");
const browseButton = document.querySelector("#browse-button");
const exportButton = document.querySelector("#export-button");
let activeJob = null;

targetInput.addEventListener("input", () => { targetOutput.value = targetInput.value; });

if (document.body.dataset.aiConfigured !== "true") {
  useAiInput.checked = false;
  document.querySelector("#ai-note").textContent = "Add OPENAI_API_KEY to enable Luna and Terra.";
}

browseButton.addEventListener("click", async () => {
  browseButton.disabled = true;
  const original = browseButton.textContent;
  browseButton.textContent = "Opening…";
  try {
    const response = await fetch("/api/folders/select", { method: "POST" });
    const data = await response.json();
    if (data.folder) folderInput.value = data.folder;
    else if (!data.supported) folderInput.focus();
  } finally {
    browseButton.disabled = false;
    browseButton.textContent = original;
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  formError.textContent = "";
  try {
    const response = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        folder: folderInput.value.trim(),
        target_count: Number(targetInput.value),
        use_ai: useAiInput.checked,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not start the analysis.");
    activeJob = data.id;
    show(progressView);
    updateProgress(data);
    await pollJob();
  } catch (error) {
    formError.textContent = error.message;
  }
});

async function pollJob() {
  while (activeJob) {
    await wait(700);
    const response = await fetch(`/api/jobs/${activeJob}`);
    const job = await response.json();
    updateProgress(job);
    if (job.status === "completed") {
      const resultResponse = await fetch(`/api/jobs/${activeJob}/results`);
      renderResults(await resultResponse.json());
      show(resultsView);
      return;
    }
    if (job.status === "failed") {
      show(setupView);
      formError.textContent = job.error || "The analysis could not finish.";
      return;
    }
  }
}

function updateProgress(job) {
  document.querySelector("#progress-message").textContent = job.message;
  document.querySelector("#progress-bar").style.width = `${job.progress}%`;
  document.querySelector("#progress-number").textContent = `${job.progress}%`;
  document.querySelector("#progress-stage").textContent = stageLabel(job.stage);
}

function stageLabel(stage) {
  return ({
    queued: "Waiting",
    scan: "Reading originals",
    duplicates: "Finding repeats",
    events: "Building timeline",
    luna: "Screening with Luna",
    terra: "Comparing with Terra",
    selection: "Balancing the shortlist",
    complete: "Complete",
  })[stage] || "Working";
}

function renderResults(data) {
  const { total, selected, rejected, events } = data.summary;
  document.querySelector("#results-subtitle").textContent =
    `${selected} keepers from ${total} photos, balanced across ${events} trip events.`;
  document.querySelector("#stats").innerHTML = [
    [total, "Photos reviewed"], [selected, "Album keepers"], [rejected, "Obvious rejects"], [events, "Trip events"],
  ].map(([number, label]) => `<div class="stat"><strong>${number}</strong><span>${label}</span></div>`).join("");

  const warningBox = document.querySelector("#warning-box");
  if (data.warnings.length) {
    warningBox.textContent = data.warnings.join(" ");
    warningBox.classList.remove("hidden");
  } else warningBox.classList.add("hidden");

  document.querySelector("#event-chips").innerHTML = data.events
    .filter(event => event.count > 0)
    .map(event => `<span class="event-chip">${escapeHtml(event.name)} · <strong>${event.count}</strong></span>`)
    .join("");
  document.querySelector("#gallery-count").textContent = `${selected} selected`;
  document.querySelector("#gallery").innerHTML = data.photos.map(photo => `
    <article class="photo-card">
      <div class="photo-card-image">
        <img src="${photo.thumbnail}" loading="lazy" alt="${escapeHtml(photo.caption || photo.event)}">
        <span class="role-pill">${escapeHtml(photo.story_role)}</span>
      </div>
      <div class="photo-card-copy">
        <strong>${escapeHtml(photo.event)}</strong>
        <p>${escapeHtml(photo.caption || photo.filename)}</p>
      </div>
    </article>`).join("");
}

exportButton.addEventListener("click", async () => {
  if (!activeJob) return;
  exportButton.disabled = true;
  exportButton.querySelector("span").textContent = "Exporting full-resolution files…";
  try {
    const response = await fetch(`/api/jobs/${activeJob}/export`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Export failed.");
    const result = document.querySelector("#export-result");
    result.textContent = `Export ready: ${data.output_folder}`;
    result.classList.remove("hidden");
  } catch (error) {
    const result = document.querySelector("#export-result");
    result.textContent = error.message;
    result.classList.remove("hidden");
  } finally {
    exportButton.disabled = false;
    exportButton.querySelector("span").textContent = "Export upload folder";
  }
});

function show(view) {
  [setupView, progressView, resultsView].forEach(item => item.classList.toggle("hidden", item !== view));
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function wait(milliseconds) { return new Promise(resolve => setTimeout(resolve, milliseconds)); }
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" })[char]);
}

