const state = {
  accounts: [],
  posts: [],
  platformSpecs: {},
  statusFilter: "",
  calYear: new Date().getFullYear(),
  calMonth: new Date().getMonth(),
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
};

const VIEW_META = {
  overview: ["Overview", "Cross-channel schedule health and engagement performance"],
  composer: ["Composer & Smart AI", "Draft, optimize, and schedule multi-platform posts"],
  calendar: ["Calendar & Queue", "Manage scheduled, draft, and published content"],
  analytics: ["Analytics", "Measure reach, engagement, and top-performing posts"],
  accounts: ["Connected Accounts", "Manage OAuth connections and token health"],
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    const msg = data.details ? data.details.join(" ") : data.error || "Request failed";
    throw new Error(msg);
  }
  return data;
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 3200);
}

function fmtDate(iso) {
  if (!iso) return "Unscheduled";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

function toLocalInputValue(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function switchView(viewName) {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewName);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewName}`);
  });
  const [title, sub] = VIEW_META[viewName] || ["Dashboard", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = sub;

  if (viewName === "overview") loadOverview();
  if (viewName === "composer") loadComposerData();
  if (viewName === "calendar") loadCalendarAndQueue();
  if (viewName === "analytics") loadAnalytics();
  if (viewName === "accounts") loadAccounts();
}

function renderSvgBarChart(containerId, timeline) {
  const el = document.getElementById(containerId);
  if (!timeline || timeline.length === 0) {
    el.innerHTML = `<div class="muted-box">No analytics timeline data yet.</div>`;
    return;
  }
  const width = 460;
  const height = 185;
  const pad = 28;
  const maxVal = Math.max(...timeline.map((t) => t.impressions), 100);
  const barW = Math.max(18, Math.floor((width - pad * 2) / timeline.length) - 10);

  const bars = timeline
    .map((pt, idx) => {
      const h = Math.max(8, Math.round(((pt.impressions / maxVal) * (height - pad * 2))));
      const x = pad + idx * (barW + 10);
      const y = height - pad - h;
      return `
        <g>
          <rect x="${x}" y="${y}" width="${barW}" height="${h}" rx="5" fill="#6366f1"></rect>
          <text x="${x + barW / 2}" y="${height - 10}" text-anchor="middle" fill="#94a3b8" font-size="10">${pt.date.slice(5)}</text>
          <title>${pt.date}: ${pt.impressions.toLocaleString()} impressions, ${pt.interactions} interactions</title>
        </g>
      `;
    })
    .join("");

  el.innerHTML = `
    <svg viewBox="0 0 ${width} ${height}" width="100%" height="190">
      <line x1="${pad}" y1="${height - pad}" x2="${width - pad}" y2="${height - pad}" stroke="#273459" />
      ${bars}
    </svg>
  `;
}

async function loadOverview() {
  const [ov, analytics, best] = await Promise.all([
    api("/api/overview"),
    api("/api/analytics"),
    api(`/api/smart/best-times?timezone=${encodeURIComponent(state.timezone)}`),
  ]);

  state.accounts = ov.accounts;
  state.platformSpecs = ov.platform_specs;
  document.getElementById("workspace-name").textContent = ov.workspace.name;
  document.getElementById("tz-display").textContent = `Timezone: ${state.timezone}`;

  const t = ov.analytics_totals;
  const counts = ov.status_counts || {};
  document.getElementById("overview-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Total Impressions</div><div class="kpi-value">${t.impressions.toLocaleString()}</div></div>
    <div class="kpi-card"><div class="kpi-label">Avg Engagement Rate</div><div class="kpi-value">${t.engagement_rate}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Scheduled Queue</div><div class="kpi-value">${counts.Scheduled || 0}</div></div>
    <div class="kpi-card"><div class="kpi-label">Published Posts</div><div class="kpi-value">${counts.Published || 0}</div></div>
  `;

  renderSvgBarChart("overview-chart", analytics.timeline);

  document.getElementById("overview-best-times").innerHTML = best.recommendations
    .slice(0, 4)
    .map(
      (slot) => `
      <div class="list-item">
        <div>
          <div class="list-item-title">${escapeHtml(slot.time_label)}</div>
          <div class="list-item-sub">Source: ${slot.source} (${slot.sample_count} samples)</div>
        </div>
        <span class="badge badge-accent">Score ${slot.score}</span>
      </div>`
    )
    .join("");

  const upEl = document.getElementById("overview-upcoming");
  if (!ov.upcoming_posts.length) {
    upEl.innerHTML = `<div class="muted-box">No scheduled posts in queue. Create one in Composer!</div>`;
  } else {
    upEl.innerHTML = ov.upcoming_posts
      .map(
        (p) => `
        <div class="list-item">
          <div>
            <div class="list-item-title">${escapeHtml(p.title)}</div>
            <div class="list-item-sub">${fmtDate(p.scheduled_at)} &bull; ${p.targets.map((x) => x.platform).join(", ")}</div>
          </div>
          <span class="badge status-${p.status}">${p.status}</span>
        </div>`
      )
      .join("");
  }
}

async function loadComposerData() {
  const [accData, best] = await Promise.all([
    api("/api/accounts"),
    api(`/api/smart/best-times?timezone=${encodeURIComponent(state.timezone)}`),
  ]);
  state.accounts = accData.accounts;

  const container = document.getElementById("composer-accounts");
  container.innerHTML = state.accounts
    .map(
      (a) => `
      <label class="account-chip">
        <input type="checkbox" name="target-acc" value="${a.id}" data-platform="${a.platform}" checked />
        <span>${escapeHtml(a.platform.toUpperCase())} (${escapeHtml(a.handle)})</span>
      </label>`
    )
    .join("");

  document.getElementById("composer-best-times").innerHTML = best.recommendations
    .map(
      (slot) => `
      <div class="list-item">
        <div>
          <div class="list-item-title">${escapeHtml(slot.time_label)}</div>
          <div class="list-item-sub">Next: ${fmtDate(slot.next_utc)}</div>
        </div>
        <button type="button" class="btn btn-secondary btn-sm apply-slot-btn" data-utc="${slot.next_utc}">
          Use Slot (${slot.score})
        </button>
      </div>`
    )
    .join("");

  document.querySelectorAll(".apply-slot-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("post-schedule-at").value = toLocalInputValue(btn.dataset.utc);
      showToast("Applied recommended time slot!");
    });
  });

  updateCharCounter();
}

function updateCharCounter() {
  const len = document.getElementById("post-content").value.length;
  const hasX = Array.from(document.querySelectorAll('input[name="target-acc"]:checked')).some(
    (cb) => cb.dataset.platform === "x"
  );
  const limit = hasX ? 280 : 3000;
  const counter = document.getElementById("char-counter");
  counter.textContent = `${len} / ${limit} chars`;
  counter.style.color = len > limit ? "#fca5a5" : "";
}

async function runSmartOptimize() {
  const content = document.getElementById("post-content").value;
  const tone = document.getElementById("optimize-tone").value;
  const firstChecked = document.querySelector('input[name="target-acc"]:checked');
  const platform = firstChecked ? firstChecked.dataset.platform : "linkedin";

  const res = await api("/api/smart/optimize", {
    method: "POST",
    body: JSON.stringify({ content, platform, tone }),
  });

  document.getElementById("opt-score-badge").textContent = `Score: ${res.score}/100`;
  const tipsHtml = res.tips.length
    ? `<ul>${res.tips.map((t) => `<li>${escapeHtml(t)}</li>`).join("")}</ul>`
    : `<p>Great structure! Your post meets length and engagement best practices.</p>`;

  const tagsHtml = res.suggested_hashtags
    .map(
      (tag) =>
        `<button type="button" class="pill add-tag-btn" data-tag="${escapeHtml(tag)}">${escapeHtml(tag)}</button>`
    )
    .join("");

  const varsHtml = res.variations
    .map(
      (v, idx) => `
      <div class="list-item" style="align-items:flex-start; flex-direction:column;">
        <div class="list-item-sub">Variation ${idx + 1}</div>
        <div style="white-space:pre-wrap; font-size:0.85rem;">${escapeHtml(v)}</div>
        <button type="button" class="btn btn-secondary btn-sm use-var-btn" data-text="${escapeHtml(v)}">Use This Copy</button>
      </div>`
    )
    .join("");

  const out = document.getElementById("optimizer-output");
  out.className = "stack-list";
  out.innerHTML = `
    <div><strong>Tips:</strong>${tipsHtml}</div>
    <div><strong>Suggested Hashtags (click to add):</strong><div class="filter-pills" style="margin-top:6px;">${tagsHtml}</div></div>
    <div class="stack-list"><strong>Rewritten Variations:</strong>${varsHtml}</div>
  `;

  out.querySelectorAll(".add-tag-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = document.getElementById("post-hashtags");
      const current = input.value.trim();
      if (!current.includes(btn.dataset.tag)) {
        input.value = current ? `${current} ${btn.dataset.tag}` : btn.dataset.tag;
      }
    });
  });

  out.querySelectorAll(".use-var-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("post-content").value = btn.dataset.text;
      updateCharCounter();
      showToast("Applied variation to composer.");
    });
  });
}

async function submitPost(status) {
  const title = document.getElementById("post-title").value.trim();
  const base_content = document.getElementById("post-content").value.trim();
  const hashtags = document.getElementById("post-hashtags").value.trim();
  const media_url = document.getElementById("post-media-url").value.trim();
  const localVal = document.getElementById("post-schedule-at").value;
  const account_ids = Array.from(document.querySelectorAll('input[name="target-acc"]:checked')).map(
    (cb) => cb.value
  );

  let scheduled_at = null;
  if (localVal) {
    scheduled_at = new Date(localVal).toISOString();
  }

  try {
    await api("/api/posts", {
      method: "POST",
      body: JSON.stringify({
        title,
        base_content,
        hashtags,
        media_url,
        account_ids,
        scheduled_at,
        timezone: state.timezone,
        status,
      }),
    });
    document.getElementById("composer-form").reset();
    updateCharCounter();
    showToast(status === "Draft" ? "Saved post as Draft." : "Post scheduled!");
    switchView("calendar");
  } catch (err) {
    showToast(`Error: ${err.message}`);
  }
}

function renderCalendarGrid(posts) {
  const year = state.calYear;
  const month = state.calMonth;
  const label = new Date(year, month, 1).toLocaleString(undefined, {
    month: "long",
    year: "numeric",
  });
  document.getElementById("cal-month-label").textContent = label;

  const firstDay = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const dows = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  const byDay = {};
  posts.forEach((p) => {
    const dtStr = p.scheduled_at || p.published_at;
    if (!dtStr) return;
    const d = new Date(dtStr);
    if (d.getFullYear() === year && d.getMonth() === month) {
      const day = d.getDate();
      byDay[day] = byDay[day] || [];
      byDay[day].push(p);
    }
  });

  const cells = dows.map((d) => `<div class="cal-dow">${d}</div>`);
  for (let i = 0; i < firstDay; i++) {
    cells.push(`<div class="cal-cell empty"></div>`);
  }
  for (let day = 1; day <= daysInMonth; day++) {
    const events = (byDay[day] || [])
      .map(
        (p) =>
          `<div class="cal-event ${p.status === "Published" ? "published" : ""}" title="${escapeHtml(p.title)}">${escapeHtml(p.title)}</div>`
      )
      .join("");
    cells.push(`<div class="cal-cell"><div class="cal-day-num">${day}</div>${events}</div>`);
  }
  document.getElementById("calendar-grid").innerHTML = cells.join("");
}

async function loadCalendarAndQueue() {
  const qs = state.statusFilter ? `?status=${encodeURIComponent(state.statusFilter)}` : "";
  const [allData, filteredData] = await Promise.all([api("/api/posts"), api(`/api/posts${qs}`)]);
  state.posts = filteredData.posts;
  renderCalendarGrid(allData.posts);

  const tbody = document.getElementById("posts-table-body");
  if (!state.posts.length) {
    tbody.innerHTML = `<tr><td colspan="5" style="color:#94a3b8;">No posts match this filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.posts
    .map(
      (p) => `
      <tr>
        <td>
          <strong>${escapeHtml(p.title)}</strong>
          <div class="list-item-sub">${escapeHtml(p.base_content.slice(0, 75))}${p.base_content.length > 75 ? "..." : ""}</div>
        </td>
        <td>${p.targets.map((t) => `<span class="badge">${escapeHtml(t.platform)}</span>`).join(" ")}</td>
        <td>${fmtDate(p.published_at || p.scheduled_at)}</td>
        <td><span class="badge status-${p.status}">${p.status}</span></td>
        <td>
          <div class="action-bar">
            ${p.status !== "Published" ? `<button class="btn btn-secondary btn-sm pub-now-btn" data-id="${p.id}">Publish Now</button>` : ""}
            <button class="btn btn-danger btn-sm del-post-btn" data-id="${p.id}">Delete</button>
          </div>
        </td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll(".pub-now-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/posts/${btn.dataset.id}/publish-now`, { method: "POST" });
      showToast("Post published and initial analytics captured!");
      loadCalendarAndQueue();
    });
  });

  tbody.querySelectorAll(".del-post-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/posts/${btn.dataset.id}`, { method: "DELETE" });
      showToast("Post deleted.");
      loadCalendarAndQueue();
    });
  });
}

async function loadAnalytics() {
  const plat = document.getElementById("analytics-platform-filter").value;
  const qs = plat ? `?platform=${encodeURIComponent(plat)}` : "";
  document.getElementById("btn-export-csv").href = `/api/analytics/export${qs}`;

  const data = await api(`/api/analytics${qs}`);
  const t = data.totals;
  document.getElementById("analytics-kpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Impressions</div><div class="kpi-value">${t.impressions.toLocaleString()}</div></div>
    <div class="kpi-card"><div class="kpi-label">Reach</div><div class="kpi-value">${t.reach.toLocaleString()}</div></div>
    <div class="kpi-card"><div class="kpi-label">Clicks</div><div class="kpi-value">${t.clicks.toLocaleString()}</div></div>
    <div class="kpi-card"><div class="kpi-label">Engagement Rate</div><div class="kpi-value">${t.engagement_rate}%</div></div>
  `;

  const maxImp = Math.max(...data.by_platform.map((p) => p.impressions), 1);
  document.getElementById("platform-breakdown").innerHTML = data.by_platform.length
    ? data.by_platform
        .map(
          (p) => `
          <div class="bar-row">
            <div style="display:flex; justify-content:space-between; font-size:0.86rem;">
              <strong>${escapeHtml(p.label)} (${p.count} posts)</strong>
              <span>${p.impressions.toLocaleString()} imp &bull; ${p.engagement_rate}% eng</span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="width:${Math.round((p.impressions / maxImp) * 100)}%"></div></div>
          </div>`
        )
        .join("")
    : `<div class="muted-box">No platform metrics recorded yet.</div>`;

  renderSvgBarChart("analytics-chart", data.timeline);

  document.getElementById("top-posts-body").innerHTML = data.top_posts
    .map(
      (r) => `
      <tr>
        <td>${escapeHtml(r.title)}</td>
        <td><span class="badge">${escapeHtml(r.platform)}</span></td>
        <td>${r.impressions.toLocaleString()}</td>
        <td>${r.likes.toLocaleString()}</td>
        <td>${r.comments.toLocaleString()}</td>
        <td>${r.shares.toLocaleString()}</td>
        <td>${r.clicks.toLocaleString()}</td>
        <td><strong>${r.engagement_rate}%</strong></td>
      </tr>`
    )
    .join("");
}

async function loadAccounts() {
  const data = await api("/api/accounts");
  state.accounts = data.accounts;
  const listEl = document.getElementById("accounts-list");
  listEl.innerHTML = data.accounts
    .map(
      (a) => `
      <div class="list-item">
        <div>
          <div class="list-item-title">${escapeHtml(a.display_name)} (${escapeHtml(a.handle)})</div>
          <div class="list-item-sub">${escapeHtml(a.platform.toUpperCase())} &bull; ${a.followers_count.toLocaleString()} followers &bull; Token expires ${fmtDate(a.token_expires_at)}</div>
        </div>
        <div class="action-bar">
          <button class="btn btn-secondary btn-sm refresh-acc-btn" data-id="${a.id}">Refresh Token</button>
          <button class="btn btn-danger btn-sm del-acc-btn" data-id="${a.id}">Disconnect</button>
        </div>
      </div>`
    )
    .join("");

  listEl.querySelectorAll(".refresh-acc-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/accounts/${btn.dataset.id}/refresh`, { method: "POST" });
      showToast("OAuth token refreshed for 30 days.");
      loadAccounts();
    });
  });

  listEl.querySelectorAll(".del-acc-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api(`/api/accounts/${btn.dataset.id}`, { method: "DELETE" });
      showToast("Social account disconnected.");
      loadAccounts();
    });
  });
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.jump));
  });

  document.getElementById("btn-quick-compose").addEventListener("click", () => switchView("composer"));
  document.getElementById("post-content").addEventListener("input", updateCharCounter);
  document.getElementById("composer-accounts").addEventListener("change", updateCharCounter);
  document.getElementById("btn-smart-optimize").addEventListener("click", runSmartOptimize);
  document.getElementById("btn-save-draft").addEventListener("click", () => submitPost("Draft"));

  document.getElementById("composer-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitPost("Scheduled");
  });

  document.getElementById("cal-prev").addEventListener("click", () => {
    state.calMonth -= 1;
    if (state.calMonth < 0) {
      state.calMonth = 11;
      state.calYear -= 1;
    }
    loadCalendarAndQueue();
  });

  document.getElementById("cal-next").addEventListener("click", () => {
    state.calMonth += 1;
    if (state.calMonth > 11) {
      state.calMonth = 0;
      state.calYear += 1;
    }
    loadCalendarAndQueue();
  });

  document.querySelectorAll("#queue-filters .pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      document.querySelectorAll("#queue-filters .pill").forEach((p) => p.classList.remove("active"));
      pill.classList.add("active");
      state.statusFilter = pill.dataset.status;
      loadCalendarAndQueue();
    });
  });

  document.getElementById("analytics-platform-filter").addEventListener("change", loadAnalytics);

  document.getElementById("btn-sync-analytics").addEventListener("click", async () => {
    const res = await api("/api/analytics/sync", { method: "POST" });
    showToast(`Synced analytics for ${res.synced_targets} published targets.`);
    loadAnalytics();
  });

  document.getElementById("btn-run-due").addEventListener("click", async () => {
    const res = await api("/api/scheduler/run-due", { method: "POST" });
    showToast(`Scheduler checked queue: ${res.count} due post(s) processed.`);
    loadOverview();
  });

  document.getElementById("connect-account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/accounts", {
        method: "POST",
        body: JSON.stringify({
          platform: document.getElementById("acc-platform").value,
          handle: document.getElementById("acc-handle").value,
          display_name: document.getElementById("acc-display-name").value,
          followers_count: Number(document.getElementById("acc-followers").value || 1000),
        }),
      });
      e.target.reset();
      showToast("Connected new social account!");
      loadAccounts();
    } catch (err) {
      showToast(`Error: ${err.message}`);
    }
  });
}

bindEvents();
loadOverview();
