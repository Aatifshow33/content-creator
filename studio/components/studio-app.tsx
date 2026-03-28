"use client";

import Image from "next/image";
import { startTransition, useEffect, useState } from "react";
import styles from "./studio.module.css";

type Summary = {
  total_runs: number;
  topics_processed: number;
  approved: number;
  posted: number;
  threads: number;
  source_link_posts: number;
  mode_counts: Record<string, number>;
  bucket_counts: Record<string, number>;
  voice_counts: Record<string, number>;
  source_category_counts: Record<string, number>;
  last_updated: string;
};

type LearningState = {
  generated_at?: string;
  lessons?: string[];
  preferences?: {
    mode_order?: string[];
    voice_order?: string[];
    source_mix_order?: string[];
  };
};

type QueueItem = {
  id: string;
  title: string;
  status: string;
  mode: string;
  voice: string;
  recommended_action: string;
  updated_at: string;
};

type SourceDetail = {
  title?: string;
  url?: string;
  domain?: string;
  category?: string;
  credibility_tier?: string;
  published?: string;
};

type SessionResponse = {
  id: string;
  trend: {
    title: string;
    source: string;
    score: number;
    description: string;
    published?: string;
    image_url?: string;
    relevance_explanation?: string;
  };
  brief: {
    topic_bucket: string;
    context: string;
    fatigue: { level?: string };
    source_details: SourceDetail[];
    lead_image_url?: string;
  };
  content: {
    twitter: {
      mode: string;
      voice: string;
      text: string;
      thread: string[];
      thread_roles: { role: string; text: string }[];
      image?: { image_url?: string };
    };
  };
  advisory: {
    confidence: number;
    risk_band: string;
    recommended_action: string;
    mainstream_heavy: boolean;
    reasons: string[];
    risk_flags: string[];
    source_strength?: {
      independent_count?: number;
      mainstream_count?: number;
      total_sources?: number;
    };
  };
  comparison?: {
    previous_mode?: string;
    current_mode?: string;
    previous_preview?: string[];
    current_preview?: string[];
    captured_at?: string;
    label?: string;
  };
  status: string;
  last_action?: string;
};

type Trend = {
  title: string;
  source: string;
  score: number;
  description: string;
  published?: string;
  image_url?: string;
  relevance_explanation?: string;
};

type DashboardPayload = {
  summary: Summary;
  learning: LearningState;
  studio_queue: QueueItem[];
  source_settings?: { mode?: string };
};

type DraftSnapshot = {
  id: string;
  createdAt: string;
  label: string;
  texts: string[];
};

const refreshMs = 30000;
const displayTimeZone = "America/New_York";
const queueFilterStorageKey = "content-agent-studio.queue-filter";
const inspectorTabStorageKey = "content-agent-studio.inspector-tab";

function draftStorageKey(sessionId: string) {
  return `content-agent-studio.draft.${sessionId}`;
}

function draftHistoryStorageKey(sessionId: string) {
  return `content-agent-studio.history.${sessionId}`;
}

function snapshotLabelFromAction(action?: string, status?: string) {
  switch (action) {
    case "generated":
      return "initial load";
    case "regenerated":
      return "after regenerate";
    case "edited":
      return "after save";
    case "approved":
      return "after approve";
    case "published":
      return "after publish";
    case "skipped":
      return "after skip";
    case "independent-angle":
      return "after independent refresh";
    default:
      return status ? `status: ${status}` : "server snapshot";
  }
}

async function readJson<T>(input: RequestInfo, init?: RequestInit): Promise<T> {
  const response = await fetch(input, {
    ...init,
    cache: "no-store",
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `Request failed: ${response.status}`);
  }

  return response.json() as Promise<T>;
}

function toneClass(kind?: string) {
  if (
    kind === "independent" ||
    kind === "publish now" ||
    kind === "fresh" ||
    kind === "approved"
  ) {
    return styles.chipPositive;
  }
  if (
    kind === "mainstream" ||
    kind === "needs edit" ||
    kind === "review carefully" ||
    kind === "high risk" ||
    kind === "skipped"
  ) {
    return styles.chipWarn;
  }
  if (kind === "thread" || kind === "wire" || kind === "source_link") {
    return styles.chipAccent;
  }
  return styles.chip;
}

function shortStamp(value?: string) {
  if (!value) return "unknown";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: displayTimeZone,
  }).format(date);
}

function shortDate(value?: string) {
  if (!value) return "undated";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    timeZone: displayTimeZone,
  }).format(date);
}

function categoryCount(sources: SourceDetail[], category: string) {
  return sources.filter((source) => source.category === category).length;
}

function textStatus(text: string) {
  const trimmed = text.trim();
  const length = trimmed.length;
  const wordCount = trimmed ? trimmed.split(/\s+/).length : 0;

  if (!trimmed) {
    return { label: "empty", tone: "warn" as const, detail: "Nothing written yet." };
  }
  if (length < 90) {
    return { label: "thin", tone: "warn" as const, detail: "Could use more context or specificity." };
  }
  if (length > 270) {
    return { label: "long", tone: "warn" as const, detail: "May be too long for a clean single post." };
  }
  if (wordCount < 14) {
    return { label: "short", tone: "warn" as const, detail: "Reads a bit light for this topic." };
  }
  return { label: "ready", tone: "good" as const, detail: "Length and density look solid." };
}

function statusClass(tone: "good" | "warn") {
  return tone === "good" ? "good" : "warn";
}

function isTypingTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT" ||
    target.isContentEditable
  );
}

function queueReadiness(item: QueueItem) {
  if (item.status === "published" || item.recommended_action === "publish now") {
    return { label: "publishable", tone: "good" as const };
  }
  if (item.recommended_action === "review carefully" || item.status === "skipped") {
    return { label: "needs work", tone: "warn" as const };
  }
  return { label: "ready", tone: "good" as const };
}

export function StudioApp() {
  const [dashboard, setDashboard] = useState<DashboardPayload | null>(null);
  const [trends, setTrends] = useState<Trend[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [session, setSession] = useState<SessionResponse | null>(null);
  const [draftTexts, setDraftTexts] = useState<string[]>([]);
  const [savedDraftTexts, setSavedDraftTexts] = useState<string[]>([]);
  const [draftHistory, setDraftHistory] = useState<DraftSnapshot[]>([]);
  const [lastSavedAt, setLastSavedAt] = useState<string>("");
  const [inspectorTab, setInspectorTab] = useState<
    "advisory" | "sources" | "compare" | "history" | "signals"
  >("advisory");
  const [queueFilter, setQueueFilter] = useState<"all" | "needs work" | "ready" | "publishable">(
    "all"
  );
  const [busy, setBusy] = useState<string>("");
  const [error, setError] = useState<string>("");

  useEffect(() => {
    try {
      const savedFilter = window.localStorage.getItem(queueFilterStorageKey);
      if (
        savedFilter === "all" ||
        savedFilter === "needs work" ||
        savedFilter === "ready" ||
        savedFilter === "publishable"
      ) {
        setQueueFilter(savedFilter);
      }

      const savedTab = window.localStorage.getItem(inspectorTabStorageKey);
      if (
        savedTab === "advisory" ||
        savedTab === "sources" ||
        savedTab === "compare" ||
        savedTab === "history" ||
        savedTab === "signals"
      ) {
        setInspectorTab(savedTab);
      }
    } catch {
      // Ignore storage failures and fall back to defaults.
    }
  }, []);

  async function loadDashboard() {
    const payload = await readJson<DashboardPayload>("/api/backend/api/data");
    setDashboard(payload);
    setSelectedSessionId((current) => {
      if (current && payload.studio_queue.some((item) => item.id === current)) return current;
      return payload.studio_queue[0]?.id ?? null;
    });
  }

  async function loadTrends() {
    const payload = await readJson<Trend[]>("/api/backend/api/trends?limit=8");
    setTrends(payload);
  }

  async function loadSession(sessionId: string) {
    const payload = await readJson<SessionResponse>(
      `/api/backend/api/session?id=${encodeURIComponent(sessionId)}`
    );
    setSession(payload);
    const twitter = payload.content.twitter;
    const serverTexts = twitter.mode === "thread" ? twitter.thread : [twitter.text];
    const snapshot: DraftSnapshot = {
      id: `${sessionId}-${Date.now()}`,
      createdAt: new Date().toISOString(),
      label: snapshotLabelFromAction(payload.last_action, payload.status),
      texts: serverTexts,
    };

    try {
      const rawHistory = window.localStorage.getItem(draftHistoryStorageKey(sessionId));
      const parsedHistory = rawHistory ? JSON.parse(rawHistory) : [];
      const history = Array.isArray(parsedHistory)
        ? parsedHistory.filter(
            (item): item is DraftSnapshot =>
              item &&
              typeof item === "object" &&
              Array.isArray(item.texts) &&
              typeof item.createdAt === "string" &&
              typeof item.label === "string"
          )
        : [];
      const latest = history[0];
      const nextHistory =
        latest && JSON.stringify(latest.texts) === JSON.stringify(serverTexts)
          ? history
          : [snapshot, ...history].slice(0, 8);
      setDraftHistory(nextHistory);
      window.localStorage.setItem(draftHistoryStorageKey(sessionId), JSON.stringify(nextHistory));
    } catch {
      setDraftHistory([snapshot]);
    }

    try {
      const saved = window.localStorage.getItem(draftStorageKey(sessionId));
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed) && parsed.every((item) => typeof item === "string")) {
          setSavedDraftTexts(serverTexts);
          setLastSavedAt(shortStamp(new Date().toISOString()));
          setDraftTexts(parsed);
          return;
        }
      }
    } catch {
      // Ignore malformed local draft state.
    }

    setSavedDraftTexts(serverTexts);
    setLastSavedAt(shortStamp(new Date().toISOString()));
    setDraftTexts(serverTexts);
  }

  useEffect(() => {
    let cancelled = false;

    async function boot() {
      try {
        await Promise.all([loadDashboard(), loadTrends()]);
      } catch (cause) {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "Failed to load studio.");
        }
      }
    }

    void boot();
    const interval = setInterval(() => {
      startTransition(() => {
        void loadDashboard().catch(() => undefined);
      });
    }, refreshMs);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  useEffect(() => {
    if (!selectedSessionId) {
      setSession(null);
      setDraftTexts([]);
      return;
    }
    void loadSession(selectedSessionId).catch((cause) => {
      setError(cause instanceof Error ? cause.message : "Failed to load session.");
    });
  }, [selectedSessionId]);

  useEffect(() => {
    try {
      window.localStorage.setItem(queueFilterStorageKey, queueFilter);
    } catch {
      // Ignore storage failures.
    }
  }, [queueFilter]);

  useEffect(() => {
    try {
      window.localStorage.setItem(inspectorTabStorageKey, inspectorTab);
    } catch {
      // Ignore storage failures.
    }
  }, [inspectorTab]);

  useEffect(() => {
    if (!selectedSessionId) return;
    try {
      window.localStorage.setItem(draftStorageKey(selectedSessionId), JSON.stringify(draftTexts));
    } catch {
      // Ignore storage failures.
    }
  }, [selectedSessionId, draftTexts]);

  function restoreSavedDraft() {
    if (!selectedSessionId) return;
    setDraftTexts(savedDraftTexts);
    try {
      window.localStorage.removeItem(draftStorageKey(selectedSessionId));
    } catch {
      // Ignore storage failures.
    }
  }

  function restoreHistorySnapshot(snapshot: DraftSnapshot) {
    setDraftTexts(snapshot.texts);
  }

  async function queueTrend(trend: Trend) {
    setBusy("queue");
    setError("");
    try {
      const created = await readJson<SessionResponse>("/api/backend/api/session/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(trend),
      });
      await loadDashboard();
      setSelectedSessionId(created.id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Failed to queue trend.");
    } finally {
      setBusy("");
    }
  }

  async function runSessionAction(path: string, body: Record<string, unknown> = {}) {
    if (!selectedSessionId) return;
    setBusy(path);
    setError("");
    try {
      await readJson(`/api/backend${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: selectedSessionId,
          texts: draftTexts,
          ...body,
        }),
      });

      if (
        path === "/api/session/edit" ||
        path === "/api/session/approve" ||
        path === "/api/session/skip"
      ) {
        try {
          window.localStorage.removeItem(draftStorageKey(selectedSessionId));
        } catch {
          // Ignore storage failures.
        }
      }

      await loadDashboard();
      await loadSession(selectedSessionId);
      setLastSavedAt(shortStamp(new Date().toISOString()));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Action failed.");
    } finally {
      setBusy("");
    }
  }

  async function updateSourceMode(mode: string) {
    setBusy("source-mode");
    setError("");
    try {
      await readJson("/api/backend/api/source-preference", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode }),
      });
      await loadDashboard();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Failed to update source mode.");
    } finally {
      setBusy("");
    }
  }

  const summary = dashboard?.summary;
  const learning = dashboard?.learning;
  const queue = dashboard?.studio_queue ?? [];
  const sourceMode = dashboard?.source_settings?.mode ?? "independent-first";
  const sourcePattern = session?.brief.source_details.length
    ? session.brief.source_details.map((item) => item.category || "unknown").join(" + ")
    : "no sources yet";
  const leadImage =
    session?.content.twitter.image?.image_url || session?.brief.lead_image_url || "";
  const displayTexts =
    session?.content.twitter.mode === "thread" ? draftTexts : draftTexts.slice(0, 1);
  const editorStatuses = displayTexts.map((text) => textStatus(text));
  const hasUnsavedChanges =
    JSON.stringify(draftTexts) !== JSON.stringify(savedDraftTexts);
  const latestHistorySnapshot = draftHistory[0];
  const isAheadOfHistory =
    hasUnsavedChanges &&
    latestHistorySnapshot &&
    JSON.stringify(draftTexts) !== JSON.stringify(latestHistorySnapshot.texts);
  const filteredQueue = queue.filter((item) => {
    if (queueFilter === "all") return true;
    return queueReadiness(item).label === queueFilter;
  });

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (isTypingTarget(event.target) || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }

      const activeQueue = filteredQueue.length ? filteredQueue : queue;
      const currentIndex = activeQueue.findIndex((item) => item.id === selectedSessionId);

      if (event.key === "j" && activeQueue.length) {
        event.preventDefault();
        const nextIndex = currentIndex >= 0 ? Math.min(currentIndex + 1, activeQueue.length - 1) : 0;
        setSelectedSessionId(activeQueue[nextIndex].id);
        return;
      }

      if (event.key === "k" && activeQueue.length) {
        event.preventDefault();
        const nextIndex = currentIndex >= 0 ? Math.max(currentIndex - 1, 0) : 0;
        setSelectedSessionId(activeQueue[nextIndex].id);
        return;
      }

      if (!selectedSessionId) return;

      if (event.key === "r") {
        event.preventDefault();
        void runSessionAction("/api/session/regenerate");
      } else if (event.key === "s") {
        event.preventDefault();
        void runSessionAction("/api/session/edit");
      } else if (event.key === "a") {
        event.preventDefault();
        void runSessionAction("/api/session/approve", { publish: false });
      } else if (event.key === "p") {
        event.preventDefault();
        void runSessionAction("/api/session/approve", { publish: true });
      } else if (event.key === "x") {
        event.preventDefault();
        void runSessionAction("/api/session/skip");
      }
    }

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [filteredQueue, queue, selectedSessionId, draftTexts]);

  return (
    <main className={styles.shell}>
      <header className={styles.topbar}>
        <div className={styles.brand}>
          <div className={styles.smallLabel}>Independent desk</div>
          <h1 className={styles.topbarTitle}>Content Agent Studio</h1>
          <p className={styles.topbarText}>
            Queue a topic, edit the draft, approve the post.
          </p>
        </div>
        <div className={styles.topbarMeta}>
          <div className={styles.chipRow}>
            <span className={styles.chipPositive}>backend live</span>
            <span className={styles.chipAccent}>refresh 30s</span>
            <span className={styles.chip}>{busy ? `busy: ${busy}` : "idle"}</span>
            <span className={styles.chip}>j/k queue</span>
            <span className={styles.chip}>r s a p x</span>
          </div>
          <div className={styles.summaryStrip}>
            <SummaryCard label="Runs" value={summary?.total_runs ?? 0} />
            <SummaryCard label="Approved" value={summary?.approved ?? 0} />
            <SummaryCard label="Posted" value={summary?.posted ?? 0} />
          </div>
        </div>
      </header>

      {error ? <div className={styles.error}>{error}</div> : null}

      <section className={styles.layout}>
        <aside className={styles.sidebar}>
          <section className={styles.panel}>
            <div className={styles.panelHeader}>
              <div>
                <div className={styles.smallLabel}>Controls</div>
                <h2 className={styles.panelTitle}>Sources</h2>
              </div>
              <span className={styles.chip}>{sourceMode}</span>
            </div>

            <label className={styles.smallLabel} htmlFor="sourceMode">
              Source bias
            </label>
            <select
              id="sourceMode"
              className={styles.select}
              value={sourceMode}
              onChange={(event) => void updateSourceMode(event.target.value)}
              disabled={busy === "source-mode"}
            >
              <option value="independent-first">Independent-first</option>
              <option value="balanced">Balanced</option>
              <option value="wire-first">Wire-first</option>
            </select>
            <p className={styles.helper}>
              {sourceMode === "wire-first"
                ? "Wire confirmation first."
                : sourceMode === "balanced"
                  ? "Independent and wire stay balanced."
                  : "Independent reporting leads. Wire backs it up."}
            </p>
          </section>

          <section className={styles.panel}>
            <div className={styles.panelHeader}>
              <div>
                <div className={styles.smallLabel}>Navigation</div>
                <h2 className={styles.panelTitle}>Queue</h2>
              </div>
              <span className={styles.chip}>{shortStamp(summary?.last_updated)}</span>
            </div>

            <div className={styles.queueFilterRow}>
              {(["all", "needs work", "ready", "publishable"] as const).map((option) => (
                <button
                  key={option}
                  className={`${styles.filterButton} ${
                    queueFilter === option ? styles.filterButtonActive : ""
                  }`}
                  onClick={() => setQueueFilter(option)}
                >
                  {option}
                </button>
              ))}
            </div>

            <div className={styles.queueList}>
              {filteredQueue.length ? (
                filteredQueue.map((item) => (
                  (() => {
                    const readiness = queueReadiness(item);
                    return (
                      <button
                        key={item.id}
                        className={`${styles.queueCard} ${
                          item.id === selectedSessionId ? styles.queueCardActive : ""
                        }`}
                        onClick={() => setSelectedSessionId(item.id)}
                      >
                        <div className={styles.cardMeta}>
                          <span>{shortStamp(item.updated_at)}</span>
                          <span className={toneClass(item.recommended_action)}>
                            {item.recommended_action}
                          </span>
                        </div>
                        <div className={styles.cardTitle}>{item.title}</div>
                        <div className={styles.chipRow}>
                          <span className={toneClass(statusClass(readiness.tone))}>
                            {readiness.label}
                          </span>
                          <span className={toneClass(item.mode)}>{item.mode}</span>
                          <span className={styles.chip}>{item.voice}</span>
                          <span className={toneClass(item.status)}>{item.status}</span>
                        </div>
                      </button>
                    );
                  })()
                ))
              ) : (
                <div className={styles.emptyMini}>
                  <strong>Nothing in queue</strong>
                  <span>
                    {queueFilter === "all"
                      ? "Pick a live topic to start a fresh draft."
                      : `No drafts match "${queueFilter}" right now.`}
                  </span>
                </div>
              )}
            </div>
          </section>

          <section className={styles.panel}>
            <div className={styles.panelHeader}>
              <div>
                <div className={styles.smallLabel}>Live intake</div>
                <h2 className={styles.panelTitle}>Live topics</h2>
              </div>
              <button
                className={styles.buttonGhost}
                onClick={() => void loadTrends()}
                disabled={busy === "queue"}
              >
                Refresh
              </button>
            </div>

            <div className={styles.trendList}>
              {trends.map((trend) => (
                <button
                  key={`${trend.source}-${trend.title}`}
                  className={styles.trendCard}
                  onClick={() => void queueTrend(trend)}
                  disabled={busy === "queue"}
                >
                  <div className={styles.cardMeta}>
                    <span>{trend.source}</span>
                    <span className={styles.chipAccent}>score {Math.round(trend.score)}</span>
                  </div>
                  <div className={styles.cardTitle}>{trend.title}</div>
                  <div className={styles.chipRow}>
                    {trend.published ? (
                      <span className={styles.chip}>{shortDate(trend.published)}</span>
                    ) : null}
                  </div>
                  {trend.relevance_explanation ? (
                    <div className={styles.trendWhy}>
                      why it passed: {trend.relevance_explanation}
                    </div>
                  ) : null}
                </button>
              ))}
            </div>
          </section>
        </aside>

        <section className={styles.main}>
          {session ? (
            <div className={styles.mainStack}>
              <section className={styles.storyPanel}>
                <div className={styles.storyHero}>
                  <div>
                    <div className={styles.storyMetaRow}>
                      <span className={styles.smallLabel}>Selected story</span>
                      <span className={styles.storyMetaValue}>
                        {shortDate(session.trend.published)}
                      </span>
                    </div>
                    <div className={styles.chipRow}>
                      <span className={toneClass(session.brief.topic_bucket)}>
                        {session.brief.topic_bucket}
                      </span>
                      <span className={toneClass(session.brief.fatigue?.level)}>
                        {session.brief.fatigue?.level ?? "fresh"}
                      </span>
                      <span className={styles.chip}>{session.trend.source}</span>
                    </div>
                    <h2 className={styles.storyTitle}>{session.trend.title}</h2>
                    <p className={styles.storyText}>{session.brief.context}</p>
                  </div>

                  <div className={styles.storyMedia}>
                    {leadImage ? (
                      <Image
                        src={leadImage}
                        alt={session.trend.title}
                        fill
                        className={styles.storyMediaImage}
                      />
                    ) : (
                      <div className={styles.storyMediaFallback}>
                        <strong>Draft preview</strong>
                        <span>
                          {session.content.twitter.mode} · {session.content.twitter.voice}
                        </span>
                      </div>
                    )}
                  </div>
                </div>

                <div className={styles.statsRow}>
                  <StatCard label="Format" value={session.content.twitter.mode} />
                  <StatCard label="Voice" value={session.content.twitter.voice} />
                  <StatCard label="Confidence" value={session.advisory.confidence} />
                  <StatCard label="Status" value={session.status} />
                </div>
              </section>

              <div className={styles.workGrid}>
                <section className={styles.editorPanel}>
                  <div className={styles.panelHeader}>
                    <div>
                      <div className={styles.smallLabel}>Draft editor</div>
                      <h2 className={styles.panelTitle}>Draft</h2>
                      <p className={styles.panelLead}>
                        Keep the copy tight, attributable, and easy to post.
                      </p>
                    </div>
                    <div className={styles.editorHeaderStatus}>
                      <span className={toneClass(session.advisory.recommended_action)}>
                        {session.advisory.recommended_action}
                      </span>
                      <span
                        className={
                          hasUnsavedChanges ? styles.chipWarn : styles.chipPositive
                        }
                      >
                        {hasUnsavedChanges ? "local changes" : "saved"}
                      </span>
                      {isAheadOfHistory ? (
                        <span className={styles.chipAccent}>ahead of snapshot</span>
                      ) : null}
                      {lastSavedAt ? (
                        <span className={styles.editorSavedAt}>last saved {lastSavedAt}</span>
                      ) : null}
                      {hasUnsavedChanges ? (
                        <button
                          className={styles.restoreButton}
                          onClick={restoreSavedDraft}
                          type="button"
                        >
                          restore saved
                        </button>
                      ) : null}
                    </div>
                  </div>

                  <div className={styles.editorStack}>
                    {displayTexts.map((text, index) => {
                      const status = editorStatuses[index];
                      return (
                        <label key={index} className={styles.editorBlock}>
                          <div className={styles.editorBlockTop}>
                            <span className={styles.smallLabel}>
                              {session.content.twitter.mode === "thread"
                                ? `Thread ${index + 1} · ${
                                    session.content.twitter.thread_roles[index]?.role ??
                                    `part_${index + 1}`
                                  }`
                                : "Tweet copy"}
                            </span>
                            <div className={styles.editorMetaRow}>
                              <span className={toneClass(statusClass(status.tone))}>
                                {status.label}
                              </span>
                              <span className={styles.editorMetric}>
                                {text.trim().length} chars
                              </span>
                              <span className={styles.editorMetric}>
                                {text.trim() ? text.trim().split(/\s+/).length : 0} words
                              </span>
                            </div>
                          </div>
                          <textarea
                            className={styles.textarea}
                            value={text}
                            onChange={(event) => {
                              const next = [...draftTexts];
                              next[index] = event.target.value;
                              setDraftTexts(next);
                            }}
                          />
                          <div className={styles.editorHint}>{status.detail}</div>
                        </label>
                      );
                    })}
                  </div>

                  <div className={styles.actionStack}>
                    <div className={styles.actionGrid}>
                      {session.advisory.mainstream_heavy ? (
                        <button
                          className={styles.button}
                          onClick={() => void runSessionAction("/api/session/independent-angle")}
                          disabled={Boolean(busy)}
                        >
                          Reframe with stronger independent sourcing
                        </button>
                      ) : null}
                      <button
                        className={styles.buttonGhost}
                        onClick={() => void runSessionAction("/api/session/regenerate")}
                        disabled={Boolean(busy)}
                      >
                        Generate another version
                      </button>
                        <button
                          className={styles.buttonGhost}
                          onClick={() => void runSessionAction("/api/session/edit")}
                          disabled={Boolean(busy)}
                        >
                        Save draft changes
                      </button>
                      <button
                        className={styles.buttonGhost}
                        onClick={() => void runSessionAction("/api/session/skip")}
                        disabled={Boolean(busy)}
                      >
                        Skip this topic
                      </button>
                    </div>
                    <div className={styles.primaryActionRow}>
                        <button
                          className={styles.button}
                          onClick={() =>
                            void runSessionAction("/api/session/approve", { publish: false })
                          }
                        disabled={Boolean(busy)}
                      >
                        Approve for later
                      </button>
                        <button
                          className={styles.buttonPrimary}
                          onClick={() =>
                            void runSessionAction("/api/session/approve", { publish: true })
                          }
                        disabled={Boolean(busy)}
                      >
                        Approve and publish
                      </button>
                    </div>
                  </div>
                </section>

                <aside className={styles.insightPanel}>
                  <div className={styles.panelHeader}>
                    <div>
                      <div className={styles.smallLabel}>Inspector</div>
                      <h3 className={styles.panelTitle}>Details</h3>
                    </div>
                  </div>

                  <div className={styles.tabRow}>
                    <button
                      className={`${styles.tabButton} ${
                        inspectorTab === "advisory" ? styles.tabButtonActive : ""
                      }`}
                      onClick={() => setInspectorTab("advisory")}
                    >
                      Advisory
                    </button>
                    <button
                      className={`${styles.tabButton} ${
                        inspectorTab === "sources" ? styles.tabButtonActive : ""
                      }`}
                      onClick={() => setInspectorTab("sources")}
                    >
                      Sources
                    </button>
                    <button
                      className={`${styles.tabButton} ${
                        inspectorTab === "compare" ? styles.tabButtonActive : ""
                      }`}
                      onClick={() => setInspectorTab("compare")}
                    >
                      Compare
                    </button>
                    <button
                      className={`${styles.tabButton} ${
                        inspectorTab === "signals" ? styles.tabButtonActive : ""
                      }`}
                      onClick={() => setInspectorTab("signals")}
                    >
                      Signals
                    </button>
                    <button
                      className={`${styles.tabButton} ${
                        inspectorTab === "history" ? styles.tabButtonActive : ""
                      }`}
                      onClick={() => setInspectorTab("history")}
                    >
                      History
                    </button>
                  </div>

                  {inspectorTab === "advisory" ? (
                    <section className={styles.panelSection}>
                      <div className={styles.smallLabel}>Editorial advisory</div>
                      <h3 className={styles.panelTitle}>Why it works</h3>
                      <div className={styles.chipRow}>
                        <span className={toneClass(session.advisory.recommended_action)}>
                          {session.advisory.recommended_action}
                        </span>
                        <span className={toneClass(session.advisory.risk_band)}>
                          {session.advisory.risk_band}
                        </span>
                      </div>
                      <div className={styles.noteList}>
                        {session.advisory.reasons.map((line) => (
                          <div key={line} className={styles.note}>
                            {line}
                          </div>
                        ))}
                        {session.advisory.risk_flags.map((line) => (
                          <div key={line} className={styles.note}>
                            {line}
                          </div>
                        ))}
                      </div>
                      <div className={styles.chipRow}>
                        <span className={styles.chip}>autosaved locally</span>
                        <span className={styles.chipPositive}>
                          independent {session.advisory.source_strength?.independent_count ?? 0}
                        </span>
                        <span className={styles.chipAccent}>
                          wire {categoryCount(session.brief.source_details, "wire")}
                        </span>
                        <span className={styles.chipWarn}>
                          mainstream {session.advisory.source_strength?.mainstream_count ?? 0}
                        </span>
                      </div>
                      <p className={styles.helper}>mix: {sourcePattern}</p>
                    </section>
                  ) : null}

                  {inspectorTab === "sources" ? (
                    <section className={styles.panelSection}>
                      <div className={styles.smallLabel}>Preferred sources</div>
                      <h3 className={styles.panelTitle}>Sources</h3>
                      <div className={styles.sourceList}>
                        {session.brief.source_details.map((source) => (
                          <div key={`${source.domain}-${source.url}`} className={styles.sourceItem}>
                            <div>
                              <div className={styles.sourceTitle}>
                                {source.title || source.domain || "Untitled source"}
                              </div>
                              <div className={styles.sourceMeta}>
                                {(source.domain || "unknown domain") +
                                  " · " +
                                  (source.credibility_tier || "unknown tier") +
                                  " · " +
                                  shortDate(source.published)}
                              </div>
                            </div>
                            <div className={styles.chipRow}>
                              <span className={toneClass(source.category)}>
                                {source.category ?? "unknown"}
                              </span>
                              {source.url ? (
                                <a
                                  href={source.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className={styles.sourceLink}
                                >
                                  open
                                </a>
                              ) : null}
                            </div>
                          </div>
                        ))}
                      </div>
                    </section>
                  ) : null}

                  {inspectorTab === "compare" ? (
                    <section className={styles.panelSection}>
                      <div className={styles.smallLabel}>Compare</div>
                      <h3 className={styles.panelTitle}>Compare</h3>
                      {session.comparison?.previous_preview?.length ? (
                        <>
                          <div className={styles.compareBox}>
                            <strong>Previous · {session.comparison.previous_mode}</strong>
                            <p className={styles.helper}>
                              {session.comparison.previous_preview.join(" ")}
                            </p>
                          </div>
                          <div className={styles.compareBox}>
                            <strong>Current · {session.comparison.current_mode}</strong>
                            <p className={styles.helper}>
                              {session.comparison.current_preview?.join(" ")}
                            </p>
                          </div>
                        </>
                      ) : (
                        <p className={styles.helper}>
                          Regenerate once and the previous draft will appear here.
                        </p>
                      )}
                    </section>
                  ) : null}

                  {inspectorTab === "signals" ? (
                    <section className={styles.panelSection}>
                      <div className={styles.smallLabel}>Learning</div>
                      <h3 className={styles.panelTitle}>Signals</h3>
                      <div className={styles.noteList}>
                        {(learning?.lessons ?? []).slice(0, 3).map((lesson) => (
                          <div key={lesson} className={styles.note}>
                            {lesson}
                          </div>
                        ))}
                      </div>
                    </section>
                  ) : null}

                  {inspectorTab === "history" ? (
                    <section className={styles.panelSection}>
                      <div className={styles.smallLabel}>Draft history</div>
                      <h3 className={styles.panelTitle}>History</h3>
                      {isAheadOfHistory ? (
                        <p className={styles.helper}>
                          The current draft is newer than the latest stored server snapshot.
                        </p>
                      ) : null}
                      <div className={styles.noteList}>
                        {draftHistory.length ? (
                          draftHistory.map((snapshot) => (
                            <div key={snapshot.id} className={styles.historyItem}>
                              <div className={styles.historyMeta}>
                                <strong>{snapshot.label}</strong>
                                <span>{shortStamp(snapshot.createdAt)}</span>
                              </div>
                              <p className={styles.helper}>
                                {snapshot.texts.join(" ").slice(0, 180)}
                                {snapshot.texts.join(" ").length > 180 ? "..." : ""}
                              </p>
                              <button
                                className={styles.restoreButton}
                                type="button"
                                onClick={() => restoreHistorySnapshot(snapshot)}
                              >
                                restore this version
                              </button>
                            </div>
                          ))
                        ) : (
                          <p className={styles.helper}>No history yet for this draft.</p>
                        )}
                      </div>
                    </section>
                  ) : null}
                </aside>
              </div>
            </div>
          ) : (
            <div className={styles.emptyState}>
              <div className={styles.smallLabel}>No active draft</div>
              <h2 className={styles.panelTitle}>Pick a topic to open the editor.</h2>
              <p className={styles.helper}>
                Use the queue for drafts already in motion or choose something new from live topics.
              </p>
            </div>
          )}
        </section>
      </section>
    </main>
  );
}

function SummaryCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div className={styles.summaryCard}>
      <div className={styles.summaryLabel}>{label}</div>
      <div className={styles.summaryValue}>{value}</div>
    </div>
  );
}

function StatCard({ label, value }: { label: string; value: string | number }) {
  return (
    <div className={styles.statCard}>
      <div className={styles.statLabel}>{label}</div>
      <div className={styles.statValue}>{value}</div>
    </div>
  );
}
