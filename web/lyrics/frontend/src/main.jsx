import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin from "wavesurfer.js/dist/plugins/regions.esm.js";
import TimelinePlugin from "wavesurfer.js/dist/plugins/timeline.esm.js";
import {
  Activity,
  ArrowDownToLine,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  AudioLines,
  Check,
  CheckCheck,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Clock3,
  Copy,
  Disc3,
  FileCheck2,
  Flag,
  Headphones,
  History,
  ListMusic,
  LoaderCircle,
  LockKeyhole,
  LogOut,
  Merge,
  MessageSquare,
  Minus,
  Music2,
  Pause,
  Play,
  Plus,
  Radio,
  Repeat2,
  RotateCcw,
  Scissors,
  Search,
  Send,
  ShieldCheck,
  SkipBack,
  SkipForward,
  SlidersHorizontal,
  Sparkles,
  Undo2,
  Users,
  Volume2,
  X,
} from "lucide-react";
import "./styles.css";

const statuses = {
  pending: "等待审核",
  accepted: "已合入",
  rejected: "已退回",
  reverted: "已撤回",
};
const fmt = (ms, precise = false) => {
  const units = precise
    ? Math.round(Math.max(0, ms || 0) / 10)
    : Math.floor(Math.max(0, ms || 0) / 1000);
  const perMinute = precise ? 6000 : 60;
  const seconds = precise
    ? ((units % perMinute) / 100).toFixed(2).padStart(5, "0")
    : String(units % 60).padStart(2, "0");
  return `${String(Math.floor(units / perMinute)).padStart(2, "0")}:${seconds}`;
};
const relativeDate = (value) =>
  new Date(value).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
const clone = (value) => JSON.parse(JSON.stringify(value));
const internalReviewMarker =
  /[\[【](?:时间|原词|词义|歌词听辨|译词|词句)?待(?:复)?核[\]】]|[，,]\s*词句待(?:复)?核(?=[\]】])/g;
const lyricText = (text) => {
  const clean = text.replace(internalReviewMarker, "");
  return clean === text
    ? text
    : clean.split("\n").map((line) => line.trim()).filter(Boolean).join("\n");
};
const lyricCues = (cues) =>
  cues.map((cue) => ({
    ...cue,
    text: lyricText(cue.text),
    translation: lyricText(cue.translation || ""),
  }));
const storage = {
  get(key) {
    try {
      return JSON.parse(localStorage.getItem(key));
    } catch {
      return null;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
      return true;
    } catch {
      return false;
    }
  },
  remove(key) {
    try {
      localStorage.removeItem(key);
    } catch {}
  },
};
async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("服务暂时没有响应，请稍后重试");
  }
  if (!response.ok) {
    const error = new Error(
      typeof data.detail === "string"
        ? data.detail
        : "提交格式不正确，请检查歌词和时间",
    );
    error.status = response.status;
    throw error;
  }
  return data;
}
const post = (path, body = {}) =>
  api(path, { method: "POST", body: JSON.stringify(body) });
function navigate(route = "") {
  window.location.hash = route ? `/${route}` : "/";
}
function saveFile(value, name) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function diffCues(before, after) {
  const old = new Map(before.map((c) => [c.id, c]));
  const current = new Map(after.map((c) => [c.id, c]));
  const out = after
    .filter((c) => JSON.stringify(c) !== JSON.stringify(old.get(c.id)))
    .map((c) => ({ before: old.get(c.id), after: c }));
  before
    .filter((c) => !current.has(c.id))
    .forEach((c) => out.push({ before: c, after: null }));
  return out;
}

function Logo() {
  return (
    <button
      className="logo"
      onClick={() => navigate()}
      aria-label="RadioSub 首页"
    >
      <span className="logo-symbol">
        <AudioLines size={23} />
      </span>
      <span>
        Radio<span className="logo-sub">Sub</span>
      </span>
      <span className="logo-divider" />
      <span className="logo-cn">歌词共校</span>
    </button>
  );
}
function App() {
  const [route, setRoute] = useState(location.hash.slice(2));
  const [tracks, setTracks] = useState([]);
  const [stats, setStats] = useState(null);
  const [error, setError] = useState("");
  const [reviewer, setReviewer] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const [toast, setToast] = useState(null);
  const toastTimer = useRef(null);
  const notify = (text, type = "success") => {
    setToast({ text, type });
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 5500);
  };
  async function refresh() {
    try {
      const [all, counts, session] = await Promise.all([
        api("/tracks"),
        api("/stats"),
        api("/reviewer/session"),
      ]);
      setTracks(all);
      setStats(counts);
      setReviewer(session.reviewer);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }
  useEffect(() => {
    refresh();
    const change = () => {
      setRoute(location.hash.slice(2));
      window.scrollTo(0, 0);
      refresh();
    };
    window.addEventListener("hashchange", change);
    return () => {
      window.removeEventListener("hashchange", change);
      clearTimeout(toastTimer.current);
    };
  }, []);
  const page = route.split("/")[0];
  return (
    <>
      <header className="site-header">
        <div className="header-inner">
          <Logo />
          <nav className="primary-nav" aria-label="主导航">
            <button
              className={!page || page === "song" ? "active" : ""}
              onClick={() => navigate()}
            >
              歌曲库
            </button>
            <button
              className={page === "activity" ? "active" : ""}
              onClick={() => navigate("activity")}
            >
              大家的贡献
            </button>
            <button
              className={page === "guide" ? "active" : ""}
              onClick={() => navigate("guide")}
            >
              参与指南
            </button>
          </nav>
          <div className="header-actions">
            <span className="live-label">
              <i /> 社区协作计划
            </span>
            <button
              className={`button outline small ${page === "review" ? "selected" : ""}`}
              onClick={() => navigate("review")}
            >
              <ShieldCheck size={15} />
              <span>审核台</span>
              {stats?.pending > 0 && (
                <b className="count-pill">{stats.pending}</b>
              )}
            </button>
          </div>
        </div>
      </header>
      <main>
        {error && (
          <div className="page-width banner error">
            {error}
            <button onClick={refresh}>重新连接</button>
          </div>
        )}
        {!stats && !error && (
          <div className="loading-page">
            <LoaderCircle className="spin" /> 正在打开歌曲库…
          </div>
        )}
        {stats && (
          <>
            {!page && <Library tracks={tracks} stats={stats} />}
            {page === "song" && (
              <Editor
                key={route.split("/")[1]}
                rid={route.split("/")[1]}
                notify={notify}
                refresh={refresh}
              />
            )}
            {page === "review" && (
              <ReviewDesk
                reviewer={reviewer}
                onLogin={() => setLoginOpen(true)}
                notify={notify}
                refresh={refresh}
              />
            )}
            {page === "activity" && <Contributions />}
            {page === "guide" && <Guide />}
            {page &&
              !["song", "review", "activity", "guide"].includes(page) && (
                <Empty
                  icon={Radio}
                  title="这里暂时没有内容"
                  text="回到歌曲库，挑一首喜欢的歌。"
                  action={() => navigate()}
                  actionLabel="返回歌曲库"
                />
              )}
          </>
        )}
      </main>
      <footer className="site-footer page-width">
        <span>
          <AudioLines size={16} /> RadioSub · 每一份认真倾听，都有回响。
        </span>
        <span>
          游戏录音限定 <span className="footer-dot">·</span> 社区校对试用版
        </span>
      </footer>
      {loginOpen && (
        <LoginDialog
          onClose={() => setLoginOpen(false)}
          onSuccess={() => {
            setReviewer(true);
            setLoginOpen(false);
            notify("已进入审核模式");
          }}
        />
      )}
      {toast && (
        <div className={`toast ${toast.type}`} role="status">
          {toast.type === "success" ? (
            <Check size={18} />
          ) : (
            <CircleHelp size={18} />
          )}
          <span>{toast.text}</span>
          <button onClick={() => setToast(null)} aria-label="关闭提示">
            <X size={16} />
          </button>
        </div>
      )}
    </>
  );
}

function Library({ tracks, stats }) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState("artist");
  const [page, setPage] = useState(1);
  useEffect(() => setPage(1), [filter, query, sort]);
  const filters = [
    ["all", ListMusic, "全部录音", tracks.length],
    [
      "uncertain",
      Flag,
      "优先待复核",
      tracks.filter(
        (t) => t.uncertain_count > 0 && !(t.lyrics_checked && t.timing_checked),
      ).length,
    ],
    [
      "pending",
      Clock3,
      "等待审核",
      tracks.filter((t) => t.pending_count > 0).length,
    ],
    ["completed", CheckCheck, "完整核对", stats.completed],
    [
      "special",
      Disc3,
      "器乐与特殊录音",
      tracks.filter((t) => t.exclusion_reason).length,
    ],
  ];
  let visible = tracks.filter((t) => {
    const match = `${t.title} ${t.artist} ${t.id}`
      .toLowerCase()
      .includes(query.toLowerCase().trim());
    return (
      match &&
      (filter === "all" ||
        (filter === "uncertain" &&
          t.uncertain_count > 0 &&
          !(t.lyrics_checked && t.timing_checked)) ||
        (filter === "pending" && t.pending_count > 0) ||
        (filter === "completed" && t.lyrics_checked && t.timing_checked) ||
        (filter === "special" && t.exclusion_reason))
    );
  });
  visible.sort((a, b) =>
    sort === "priority"
      ? b.uncertain_count - a.uncertain_count || a.title.localeCompare(b.title)
      : sort === "title"
        ? a.title.localeCompare(b.title)
        : a.artist.localeCompare(b.artist),
  );
  const start = () => {
    const candidates = tracks.filter(
      (t) => t.cue_count > 0 && t.audio_available,
    );
    const candidate = candidates[Math.floor(Math.random() * candidates.length)];
    if (candidate) navigate(`song/${candidate.id}`);
  };
  return (
    <div className="page-width library-page">
      <section className="hero">
        <div className="hero-copy">
          <div className="eyebrow">
            <span className="tiny-line" /> RADIOSUB COMMUNITY PROJECT{" "}
            <span className="beta">试用版</span>
          </div>
          <h1>
            一起，把每一句<span>听清。</span>
          </h1>
          <p>
            为游戏里的音乐，补上更准确的歌词与时间轴。
            <br />
            选一首你喜欢的歌，改好一句，也是一份贡献。
          </p>
          <div className="hero-buttons">
            <button
              className="button dark"
              onClick={start}
              title="随机挑一首歌开始校对"
            >
              Lucky Me <ArrowUpRight size={18} />
            </button>
            <button className="text-button" onClick={() => navigate("guide")}>
              第一次来？看看指南 <ArrowRight size={15} />
            </button>
          </div>
          <div className="hero-note">
            <Headphones size={14} /> 戴上耳机，参与只需要几分钟
          </div>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="art-top">
            <span>MADE BY LISTENERS.</span>
            <span>VOL. 01</span>
          </div>
          <div className="vinyl">
            <div className="vinyl-ring" />
            <div className="vinyl-label">
              <AudioLines size={35} />
              <small>RADIO SUB</small>
            </div>
            <div className="vinyl-hole" />
          </div>
          <div className="art-caption">
            <span>
              GOOD MUSIC.
              <br />
              BETTER LYRICS.
            </span>
            <ArrowUpRight size={32} />
          </div>
          <div className="art-sticker">
            <Headphones size={18} />
            <span>
              你的耳朵
              <br />
              <strong>很有用。</strong>
            </span>
          </div>
        </div>
      </section>
      <section className="stats-strip" aria-label="项目进度">
        <Stat
          icon={Disc3}
          value={stats.total}
          label="游戏录音"
          detail="以具体录音版本为准"
        />
        <Stat
          icon={ListMusic}
          value={stats.with_cues}
          label="份歌词底稿"
          detail="等待大家一起打磨"
        />
        <Stat
          icon={Flag}
          value={stats.uncertain_cues}
          label="句标记待复核"
          detail="这些地方最需要帮助"
        />
        <Stat
          icon={CheckCheck}
          value={stats.completed}
          label="首完整核对"
          detail="歌词与时间轴均已确认"
        />
      </section>
      <div className="library-layout">
        <aside className="library-sidebar">
          <div className="sidebar-label">发现与参与</div>
          <div className="filter-list">
            {filters.map(([key, Icon, label, count]) => (
              <button
                key={key}
                className={filter === key ? "active" : ""}
                onClick={() => setFilter(key)}
              >
                <Icon size={17} />
                <span>{label}</span>
                <small>{count}</small>
              </button>
            ))}
          </div>
          <div className="sidebar-tip">
            <span className="tip-icon">
              <Headphones size={20} />
            </span>
            <h3>不必一次改完整首</h3>
            <p>纠正一个词、调准一句时间，或者标出听不清的地方，都能帮上忙。</p>
            <button className="text-button" onClick={() => navigate("guide")}>
              了解怎么参与 <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="sidebar-source">
            <LockKeyhole size={13} /> 仅使用我们的游戏录音
          </div>
        </aside>
        <section className="song-library" aria-label="歌曲列表">
          <div className="section-heading">
            <div>
              <div className="eyebrow muted">FIND YOUR NEXT TRACK</div>
              <h2>
                {filters.find((f) => f[0] === filter)?.[2]}{" "}
                <span>{visible.length}</span>
              </h2>
            </div>
            <span className="library-hint">从你熟悉的旋律开始</span>
          </div>
          <div className="library-toolbar">
            <div className="search-field">
              <Search size={18} />
              <input
                aria-label="搜索歌名、歌手或录音 ID"
                placeholder="搜索歌名、歌手或录音 ID…"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
              {query && (
                <button onClick={() => setQuery("")} aria-label="清空搜索">
                  <X size={15} />
                </button>
              )}
            </div>
            <label className="sort-field">
              <SlidersHorizontal size={15} />
              <select
                value={sort}
                onChange={(e) => setSort(e.target.value)}
                aria-label="歌曲排序"
              >
                <option value="artist">按歌手排序</option>
                <option value="title">按歌名排序</option>
                <option value="priority">待复核最多优先</option>
              </select>
              <ChevronDown size={13} />
            </label>
          </div>
          <div className="table-head">
            <span>歌曲 / 歌手</span>
            <span>录音时长</span>
            <span>校对状态</span>
            <span />
          </div>
          <div className="song-rows">
            {visible.slice((page - 1) * 16, page * 16).map((track, index) => (
              <TrackRow key={track.id} track={track} index={index} />
            ))}
          </div>
          {!visible.length && (
            <Empty
              icon={Search}
              title={query ? "没有找到这首歌" : "这里还没有录音"}
              text={
                query
                  ? "换个歌名、歌手或录音 ID 试试。"
                  : "新的贡献会出现在这里。"
              }
            />
          )}
          {visible.length > 0 && (
            <div className="pagination">
              <span>
                显示 {(page - 1) * 16 + 1}–{Math.min(page * 16, visible.length)}
                ，共 {visible.length} 个录音
              </span>
              <div>
                <button
                  className="icon-button"
                  disabled={page === 1}
                  onClick={() => setPage(page - 1)}
                  aria-label="上一页"
                >
                  <ChevronLeft size={17} />
                </button>
                <span>
                  {page} / {Math.ceil(visible.length / 16)}
                </span>
                <button
                  className="icon-button"
                  disabled={page * 16 >= visible.length}
                  onClick={() => setPage(page + 1)}
                  aria-label="下一页"
                >
                  <ChevronRight size={17} />
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
      <div className="community-banner">
        <span className="community-icon">
          <Users size={25} />
        </span>
        <div>
          <h3>一首歌，可以由很多人一起完成。</h3>
          <p>你熟悉的那一句，可能正是别人反复听不清的那一句。</p>
        </div>
        <button className="text-button" onClick={() => navigate("activity")}>
          看看大家的贡献 <ArrowUpRight size={17} />
        </button>
      </div>
    </div>
  );
}
function Stat({ icon: Icon, value, label, detail }) {
  return (
    <div className="stat">
      <Icon size={18} />
      <div>
        <div className="stat-value">
          {value.toLocaleString()}
          <span>{label}</span>
        </div>
        <p>{detail}</p>
      </div>
    </div>
  );
}
function Artwork({ track, large = false }) {
  const palette = ["sage", "rust", "blue", "sand", "mauve"];
  const color = palette[parseInt(track.id.slice(0, 2), 16) % palette.length];
  return (
    <div
      className={`track-art ${color} ${large ? "large" : ""}`}
      aria-hidden="true"
    >
      <Disc3 size={large ? 50 : 31} />
      <span>{track.title.slice(0, 1).toUpperCase()}</span>
    </div>
  );
}
function TrackRow({ track }) {
  const complete = track.lyrics_checked && track.timing_checked;
  return (
    <button className="track-row" onClick={() => navigate(`song/${track.id}`)}>
      <div className="track-identity">
        <Artwork track={track} />
        <div>
          <h3>{track.title}</h3>
          <p>
            {track.artist}
            <span className="recording-id">· {track.id}</span>
          </p>
        </div>
      </div>
      <span className="track-duration">{fmt(track.duration_ms)}</span>
      <div className="track-status">
        {complete ? (
          <span className="badge green">
            <CheckCheck size={12} />
            完整核对
          </span>
        ) : track.pending_count ? (
          <span className="badge blue">
            <Clock3 size={12} />
            {track.pending_count} 份待审核
          </span>
        ) : track.uncertain_count ? (
          <span className="badge orange">
            <Flag size={12} />
            {track.uncertain_count} 句待复核
          </span>
        ) : (
          <span className="badge neutral">
            {track.cue_count
              ? track.review_policy
                ? "沿用当前版"
                : "等待校对"
              : "待补歌词"}
          </span>
        )}
        <small>
          {track.cue_count ? `${track.cue_count} 句歌词` : "可试听后补充"}
        </small>
      </div>
      <span className="row-action">
        参与校对 <ArrowUpRight size={16} />
      </span>
    </button>
  );
}

function Empty({ icon: Icon = Headphones, title, text, action, actionLabel }) {
  return (
    <div className="empty-state">
      <span>
        <Icon size={28} />
      </span>
      <h3>{title}</h3>
      <p>{text}</p>
      {action && (
        <button className="button dark" onClick={action}>
          {actionLabel}
        </button>
      )}
    </div>
  );
}
function GrowingTextarea(props) {
  const element = useRef(null);
  useLayoutEffect(() => {
    const el = element.current;
    const fit = () => {
      el.style.height = "0px";
      el.style.height = `${el.scrollHeight}px`;
    };
    fit();
    const observer = new ResizeObserver(() => {
      if (el.clientWidth !== Number(el.dataset.width)) {
        el.dataset.width = el.clientWidth;
        fit();
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [props.value]);
  return <textarea {...props} ref={element} rows="1" />;
}
function Modal({ title, onClose, children, wide = false }) {
  const dialog = useRef(null);
  const previousFocus = useRef(document.activeElement);
  useEffect(() => {
    const old = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const focusable = () =>
      [
        ...dialog.current.querySelectorAll(
          "button,input,textarea,select,a[href]",
        ),
      ].filter((e) => !e.disabled);
    focusable()[0]?.focus();
    const keydown = (e) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab") {
        const list = focusable(),
          first = list[0],
          last = list[list.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last?.focus();
        }
        if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener("keydown", keydown);
    return () => {
      document.body.style.overflow = old;
      document.removeEventListener("keydown", keydown);
      previousFocus.current?.focus();
    };
  }, []);
  return (
    <div
      className="modal-backdrop"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <section
        className={`modal ${wide ? "wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        ref={dialog}
      >
        <div className="modal-title">
          <h2>{title}</h2>
          <button className="icon-button" onClick={onClose} aria-label="关闭">
            <X size={20} />
          </button>
        </div>
        {children}
      </section>
    </div>
  );
}
function LoginDialog({ onClose, onSuccess }) {
  const [key, setKey] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await post("/reviewer/login", { key });
      onSuccess();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="进入审核模式" onClose={onClose}>
      <form onSubmit={submit}>
        <p className="modal-intro">
          审核者可以听取修改、合入修订，或将需要再确认的内容退回。
        </p>
        <label className="field-label">
          审核密钥
          <input
            type="password"
            autoComplete="current-password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="由项目维护者提供"
            required
          />
        </label>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="button dark full" disabled={busy}>
          {busy ? (
            <LoaderCircle className="spin" size={17} />
          ) : (
            <ShieldCheck size={17} />
          )}
          进入审核台
        </button>
      </form>
    </Modal>
  );
}

function AudioPlayer({
  track,
  cues,
  selected,
  onSelect,
  onTiming,
  controls,
  editable = true,
  onPosition,
  onPlaybackChange,
}) {
  const container = useRef(null),
    wave = useRef(null),
    regions = useRef(null),
    latest = useRef({});
  const [ready, setReady] = useState(false),
    [error, setError] = useState("");
  const [playing, setPlaying] = useState(false),
    [position, setPosition] = useState(0);
  const [kind, setKind] = useState("original"),
    [speed, setSpeed] = useState(1),
    [loop, setLoop] = useState(false),
    [zoom, setZoom] = useState(48);
  const keepPosition = useRef(0),
    loadGeneration = useRef(0);
  latest.current = {
    cues,
    selected,
    onSelect,
    onTiming,
    loop,
    speed,
    onPosition,
    onPlaybackChange,
  };
  useEffect(() => {
    setReady(false);
    setError("");
    setPlaying(false);
    if (!track.audio_available) {
      setError("对应游戏录音暂时不可用，请联系维护者确认素材盘。");
      return;
    }
    const generation = ++loadGeneration.current;
    const ws = WaveSurfer.create({
      container: container.current,
      height: 105,
      waveColor: "#c0c9be",
      progressColor: "#334d41",
      cursorColor: "#e9633d",
      cursorWidth: 2,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      minPxPerSec: zoom,
      autoScroll: true,
      autoCenter: true,
      normalize: true,
      plugins: [
        TimelinePlugin.create({
          height: 22,
          style: { fontSize: "10px", color: "#7b827c" },
        }),
      ],
    });
    const rp = ws.registerPlugin(RegionsPlugin.create());
    wave.current = ws;
    regions.current = rp;
    ws.on("ready", () => {
      if (generation !== loadGeneration.current) return;
      setReady(true);
      ws.setPlaybackRate(latest.current.speed);
      ws.setTime(Math.min(keepPosition.current, ws.getDuration()));
    });
    ws.on("error", (e) => {
      if (generation === loadGeneration.current && e.name !== "AbortError")
        setError("音频未能加载。请确认游戏录音可访问，再刷新页面。");
    });
    ws.on("play", () => {
      setPlaying(true);
      latest.current.onPlaybackChange?.(true);
    });
    ws.on("pause", () => {
      setPlaying(false);
      latest.current.onPlaybackChange?.(false);
    });
    ws.on("finish", () => {
      setPlaying(false);
      latest.current.onPlaybackChange?.(false);
    });
    ws.on("timeupdate", (seconds) => {
      const cue = latest.current.cues[latest.current.selected];
      if (latest.current.loop && cue && seconds >= cue.end_ms / 1000) {
        ws.setTime(cue.start_ms / 1000);
        return;
      }
      const ms = Math.round(seconds * 1000);
      setPosition(ms);
      keepPosition.current = seconds;
      latest.current.onPosition?.(ms);
    });
    rp.on("region-updated", (r) =>
      latest.current.onTiming?.(
        Math.round(r.start * 1000),
        Math.round(r.end * 1000),
      ),
    );
    ws.load(`/api/audio/${track.id}/${kind}`).catch((e) => {
      if (generation === loadGeneration.current && e.name !== "AbortError")
        setError("音频未能加载，请刷新后重试。");
    });
    return () => {
      ++loadGeneration.current;
      ws.destroy();
      wave.current = null;
      regions.current = null;
    };
  }, [track.id, kind, track.audio_available]);
  const cue = cues[selected];
  useEffect(() => {
    if (!ready || !regions.current || !wave.current) return;
    regions.current.clearRegions();
    if (cue)
      regions.current.addRegion({
        id: cue.id,
        start: cue.start_ms / 1000,
        end: cue.end_ms / 1000,
        color: "rgba(233,99,61,.14)",
        drag: editable,
        resize: editable,
        minLength: 0.05,
      });
  }, [ready, selected, cue?.start_ms, cue?.end_ms, editable]);
  useEffect(() => {
    if (ready) wave.current?.setPlaybackRate(speed);
  }, [speed, ready]);
  useEffect(() => {
    if (ready) wave.current?.zoom(zoom);
  }, [zoom, ready]);
  const seek = (ms) => {
    if (ready)
      wave.current?.setTime(
        Math.max(0, Math.min(ms, track.duration_ms)) / 1000,
      );
  };
  const toggle = () => {
    if (ready)
      wave.current
        ?.playPause()
        .catch(() => setError("播放失败，请再次点击播放。"));
  };
  const playCue = (index = selected) => {
    const c = cues[index];
    if (!c || !ready) return;
    latest.current.selected = index;
    onSelect?.(index);
    seek(c.start_ms);
    wave.current.play().catch(() => setError("播放失败，请再次点击播放。"));
  };
  useEffect(() => {
    if (editable) return;
    const keydown = (e) => {
      if (
        e.code === "Space" &&
        !["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(e.target.tagName)
      ) {
        e.preventDefault();
        if (wave.current) wave.current.playPause().catch(() => {});
      }
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [editable]);
  if (controls)
    controls.current = {
      seek,
      toggle,
      playCue,
      position: () => Math.round((wave.current?.getCurrentTime() || 0) * 1000),
    };
  return (
    <section className="audio-player" aria-label="游戏录音播放器">
      <div className="player-heading">
        <div className="audio-source">
          <Volume2 size={15} />
          <button
            className={kind === "original" ? "active" : ""}
            onClick={() => setKind("original")}
          >
            游戏原音
          </button>
          {track.vocals_available && (
            <button
              className={kind === "vocals" ? "active" : ""}
              onClick={() => setKind("vocals")}
            >
              分离人声
            </button>
          )}
        </div>
        <span className="player-recording">
          录音 {track.id} <i /> {fmt(track.duration_ms)}
        </span>
      </div>
      <div className="waveform-shell">
        <div ref={container} className="waveform" />
        {!ready && !error && (
          <div className="wave-loading">
            <LoaderCircle className="spin" size={18} />
            正在加载游戏录音…
          </div>
        )}
      </div>
      {error && (
        <p className="audio-error" role="alert">
          {error}
        </p>
      )}
      <div className="player-controls">
        <div className="transport">
          <button
            className="icon-button"
            title="上一句"
            aria-label="上一句"
            disabled={!ready || selected <= 0}
            onClick={() => playCue(selected - 1)}
          >
            <SkipBack size={18} />
          </button>
          <button
            className="play-button"
            aria-label={playing ? "暂停" : "播放"}
            disabled={!ready}
            onClick={toggle}
          >
            {playing ? (
              <Pause size={20} fill="currentColor" />
            ) : (
              <Play size={20} fill="currentColor" />
            )}
          </button>
          <button
            className="icon-button"
            title="下一句"
            aria-label="下一句"
            disabled={!ready || selected >= cues.length - 1}
            onClick={() => playCue(selected + 1)}
          >
            <SkipForward size={18} />
          </button>
          <span className="play-position">
            {fmt(position, true)} <span>/ {fmt(track.duration_ms)}</span>
          </span>
        </div>
        <div className="play-options">
          <button
            className={`icon-button ${loop ? "active" : ""}`}
            onClick={() => setLoop(!loop)}
            title="循环当前句"
            aria-label="循环当前句"
            aria-pressed={loop}
          >
            <Repeat2 size={18} />
          </button>
          <select
            value={speed}
            onChange={(e) => setSpeed(Number(e.target.value))}
            aria-label="播放速度"
          >
            <option value="0.5">0.5×</option>
            <option value="0.75">0.75×</option>
            <option value="1">1.0×</option>
            <option value="1.25">1.25×</option>
          </select>
          <div className="zoom-control" role="group" aria-label="时间轴缩放">
            <button
              className="icon-button"
              aria-label="缩小时间轴"
              title="缩小时间轴"
              disabled={zoom <= 12}
              onClick={() => setZoom(Math.max(12, zoom - 12))}
            >
              <Minus size={15} />
            </button>
            <input
              type="range"
              min="12"
              max="192"
              step="12"
              value={zoom}
              onChange={(e) => setZoom(Number(e.target.value))}
              aria-label="波形缩放"
            />
            <button
              className="icon-button"
              aria-label="放大时间轴"
              title="放大时间轴"
              disabled={zoom >= 192}
              onClick={() => setZoom(Math.min(192, zoom + 12))}
            >
              <Plus size={15} />
            </button>
          </div>
        </div>
      </div>
      <div className="player-caption">
        <span>
          {editable
            ? "拖动橙色区域调整当前句的时间范围"
            : "点击播放，听取修改所在的片段"}
        </span>
        <span>
          <kbd>空格</kbd> 播放 / 暂停
        </span>
      </div>
    </section>
  );
}

function VotePanel({ track, blocked, onChange, notify }) {
  const [status, setStatus] = useState(track.voting || null);
  const [lyrics, setLyrics] = useState(false),
    [timing, setTiming] = useState(false);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    let active = true;
    setStatus(track.voting || null);
    setLyrics(false);
    setTiming(false);
    setError("");
    api(`/tracks/${track.id}/votes`)
      .then((value) => {
        if (active) setStatus(value);
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [track.id, track.baseline_id, track.revision]);
  const stale =
    status &&
    (status.baseline_id !== track.baseline_id ||
      status.revision !== track.revision);
  const required = status?.required || track.vote_threshold || 3;
  async function reload() {
    setLoading(true);
    setError("");
    try {
      setStatus(await api(`/tracks/${track.id}/votes`));
    } catch (e) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }
  async function vote(withdraw = false) {
    setBusy(true);
    setError("");
    try {
      const version = {
        baseline_id: track.baseline_id,
        revision: track.revision,
      };
      const value = withdraw
        ? await api(`/tracks/${track.id}/votes`, {
            method: "DELETE",
            body: JSON.stringify(version),
          })
        : await post(`/tracks/${track.id}/votes`, {
            ...version,
            lyrics_checked: lyrics,
            timing_checked: timing,
          });
      setStatus(value);
      setLyrics(false);
      setTiming(false);
      onChange(value);
      notify(
        withdraw
          ? "已撤回你的确认票"
          : value.completed
            ? "确认票已记录，这一版已达到完整核对标准"
            : "确认票已记录，谢谢你完整听校这首歌",
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className={`vote-panel ${status?.completed ? "confirmed" : ""}`}
      aria-labelledby="track-vote-heading"
    >
      <div className="vote-panel-heading">
        <span className="vote-symbol">
          {status?.completed ? <CheckCheck size={24} /> : <Users size={24} />}
        </span>
        <div>
          <h2 id="track-vote-heading">
            {status?.completed
              ? "这一版已完整核对"
              : track.lyric_reference
                ? "原词已有依据，一起核准时间"
                : "一起确认，这一版整首无误"}
          </h2>
          <p>
            {status?.verification_source === "reviewer"
              ? "维护者已完整核对。你也可以听完后留下确认票。"
              : `收到 ${required} 个不同 IP 的确认后，自动标为完整核对。`}
          </p>
        </div>
        <div className="vote-counter">
          <strong>
            {status?.count ?? 0}
            <span> / {required}</span>
          </strong>
          <span>整首确认票</span>
        </div>
        <button
          className="icon-button"
          aria-label="刷新确认票数"
          title="刷新确认票数"
          onClick={reload}
          disabled={busy || loading}
        >
          <RotateCcw size={16} className={loading ? "spin" : ""} />
        </button>
      </div>
      <progress
        className="vote-progress"
        max={required}
        value={Math.min(status?.count || 0, required)}
        aria-label="整首核对确认进度"
      />
      {stale ? (
        <p className="vote-blocked">
          网站已有新底稿或修订，请重新载入歌词并核对后再投票。
        </p>
      ) : status?.voted ? (
        <div className="vote-already">
          <span>
            <Check size={17} />
            你的 IP 已确认这一版，同一 IP 不会重复计票。
          </span>
          <button
            className="text-button"
            onClick={() => vote(true)}
            disabled={busy}
          >
            撤回我的确认
          </button>
        </div>
      ) : blocked ? (
        <p className="vote-blocked">
          当前有本机草稿或旧版本内容。请先处理草稿，再为网站上的当前版本投票。
        </p>
      ) : (
        <div className="vote-confirmation">
          <div className="vote-checks">
            <label>
              <input
                type="checkbox"
                checked={lyrics}
                onChange={(e) => setLyrics(e.target.checked)}
                disabled={busy || !status?.can_vote}
              />
              {track.lyric_reference
                ? "已按外部原词确认游戏中的演唱段落"
                : "已完整听校原语歌词和中文译词"}
            </label>
            <label>
              <input
                type="checkbox"
                checked={timing}
                onChange={(e) => setTiming(e.target.checked)}
                disabled={busy || !status?.can_vote}
              />
              已核对每句的开始和结束时间
            </label>
          </div>
          <button
            className="button dark"
            disabled={busy || !status?.can_vote || !lyrics || !timing}
            onClick={() => vote()}
          >
            {busy ? (
              <LoaderCircle className="spin" size={17} />
            ) : (
              <CheckCheck size={17} />
            )}
            我已核对，整首无误
          </button>
        </div>
      )}
      <div className="vote-footnote">
        <LockKeyhole size={12} />
        <span>
          同一 IP 对每首歌的每个版本限一票。修订合入后，新版重新计票。
        </span>
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

function LyricReference({ reference, selected, onUse }) {
  if (!reference) return null;
  return (
    <details className="lyric-reference">
      <summary>
        <span><FileCheck2 size={17} /> 原词基准：{reference.source}</span>
        <span>{reference.lines.length} 行原词 <ChevronDown size={14} /></span>
      </summary>
      <div className="lyric-reference-body">
        <div className="lyric-reference-meta">
          <a href={reference.url} target="_blank" rel="noreferrer">
            {reference.title} · {reference.artists.join(" / ")} <ArrowUpRight size={14} />
          </a>
          <p>原词以此来源为准，时间以游戏录音为准。选中第 {selected + 1} 句，采用原词时保留该句时间。</p>
        </div>
        <ol className="lyric-reference-list">
          {reference.lines.map((line, index) => (
            <li key={index}>
              <span>{line}</span>
              <button type="button" onClick={() => onUse(line)} title={`用作第 ${selected + 1} 句原词`}>
                采用
              </button>
            </li>
          ))}
        </ol>
      </div>
    </details>
  );
}

function Editor({ rid, notify, refresh }) {
  const [track, setTrack] = useState(null),
    [cues, setCues] = useState([]),
    [selected, setSelected] = useState(0);
  const [playingCue, setPlayingCue] = useState(-1);
  const [following, setFollowing] = useState(true);
  const [isPlaying, setIsPlaying] = useState(false);
  const cueList = useRef(null),
    activeCue = useRef(-1);
  const [error, setError] = useState(""),
    [baseRevision, setBaseRevision] = useState(0);
  const [baselineId, setBaselineId] = useState("");
  const [reviewPolicy, setReviewPolicy] = useState("");
  const [submitOpen, setSubmitOpen] = useState(false),
    [historyOpen, setHistoryOpen] = useState(false);
  const [onlyUncertain, setOnlyUncertain] = useState(false),
    [undoStack, setUndoStack] = useState([]);
  const [saved, setSaved] = useState(true),
    [exportOpen, setExportOpen] = useState(false);
  const player = useRef(null),
    position = useRef(0),
    loaded = useRef(false);
  const draftKey = `radiosub-draft-${rid}`;
  const dirty = track && JSON.stringify(cues) !== JSON.stringify(track.cues);
  const changed = track ? diffCues(track.cues, cues).length : 0;
  async function load(useDraft = true) {
    try {
      const data = await api(`/tracks/${rid}`);
      const draft = useDraft ? storage.get(draftKey) : null;
      setTrack(data);
      setCues(lyricCues(draft?.cues || clone(data.cues)));
      setBaseRevision(draft?.base_revision ?? data.revision);
      setBaselineId(draft ? draft.baseline_id || "" : data.baseline_id || "");
      setReviewPolicy(
        draft ? draft.review_policy || "" : data.review_policy || "",
      );
      setSelected(0);
      setPlayingCue(-1);
      activeCue.current = -1;
      setUndoStack([]);
      setError("");
      loaded.current = true;
      if (draft?.cues) notify("已恢复这台设备上保存的草稿", "info");
    } catch (e) {
      setError(e.message);
    }
  }
  useEffect(() => {
    load();
  }, [rid]);
  useEffect(() => {
    if (!loaded.current || !track) return;
    if (dirty)
      setSaved(
        storage.set(draftKey, {
          cues,
          base_revision: baseRevision,
          baseline_id: baselineId,
          review_policy: reviewPolicy,
          updated_at: new Date().toISOString(),
        }),
      );
    else storage.remove(draftKey);
  }, [cues, track, baseRevision, baselineId, reviewPolicy]);
  useLayoutEffect(() => {
    if (!following || playingCue < 0 || !cueList.current) return;
    setSelected(playingCue);
    const list = cueList.current;
    const row = list.querySelector(`[data-cue-index="${playingCue}"]`);
    if (!row) return;
    const top = Math.max(
      0,
      list.scrollTop +
        row.getBoundingClientRect().top -
        list.getBoundingClientRect().top -
        12,
    );
    if (Math.abs(list.scrollTop - top) > 2)
      list.scrollTo({
        top,
        behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "instant"
          : "smooth",
      });
  }, [following, playingCue, selected, cues]);
  function resumeFollowing(index = activeCue.current) {
    setOnlyUncertain(false);
    setFollowing(true);
    if (index >= 0) setSelected(index);
  }
  function followPosition(ms) {
    position.current = ms;
    const index = cues.findIndex((c) => c.start_ms <= ms && ms < c.end_ms);
    if (index !== activeCue.current) {
      activeCue.current = index;
      setPlayingCue(index);
    }
  }
  function change(next, remember = true) {
    setFollowing(false);
    if (remember) setUndoStack((stack) => [...stack.slice(-29), clone(cues)]);
    setCues(lyricCues(next));
  }
  function update(index, patch, remember = true) {
    change(
      cues.map((c, i) => (i === index ? { ...c, ...patch } : c)),
      remember,
    );
  }
  function timing(start, end) {
    if (!cues[selected]) return;
    update(selected, {
      start_ms: Math.max(0, Math.min(start, track.duration_ms - 1)),
      end_ms: Math.max(1, Math.min(end, track.duration_ms)),
    });
  }
  function select(index, seek = true) {
    setSelected(index);
    if (seek) {
      resumeFollowing(index);
      player.current?.seek(cues[index].start_ms);
    } else setFollowing(false);
  }
  function mark(which) {
    const c = cues[selected];
    if (!c) return;
    const ms = player.current?.position() ?? position.current;
    timing(
      which === "start" ? ms : c.start_ms,
      which === "end" ? ms : c.end_ms,
    );
  }
  useEffect(() => {
    const keydown = (e) => {
      if (
        submitOpen ||
        historyOpen ||
        ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(e.target.tagName) ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      )
        return;
      if (e.code === "Space") {
        e.preventDefault();
        player.current?.toggle();
      }
      if (e.key === "[") {
        e.preventDefault();
        mark("start");
      }
      if (e.key === "]") {
        e.preventDefault();
        mark("end");
      }
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        player.current?.seek(position.current - 2000);
      }
      if (e.key === "ArrowRight") {
        e.preventDefault();
        player.current?.seek(position.current + 2000);
      }
    };
    window.addEventListener("keydown", keydown);
    return () => window.removeEventListener("keydown", keydown);
  }, [cues, selected, submitOpen, historyOpen]);
  const undo = () => {
    if (!undoStack.length) return;
    setFollowing(false);
    setCues(undoStack[undoStack.length - 1]);
    setUndoStack(undoStack.slice(0, -1));
    setSelected(Math.min(selected, undoStack[undoStack.length - 1].length - 1));
  };
  const add = () => {
    const index = cues.length ? selected + 1 : 0;
    const start =
      cues[selected]?.end_ms ??
      Math.min(position.current, track.duration_ms - 1000);
    const end = Math.min(
      cues[index]?.start_ms ?? track.duration_ms,
      start + 3000,
    );
    if (end - start < 50) {
      notify("这里没有空隙。请先调整相邻句的边界，再插入新句。", "info");
      return;
    }
    const next = [...cues];
    next.splice(index, 0, {
      id: `new-${crypto.randomUUID()}`,
      start_ms: start,
      end_ms: end,
      text: "",
      translation: "",
      uncertain: false,
    });
    change(next);
    setSelected(index);
    setOnlyUncertain(false);
  };
  const split = () => {
    const c = cues[selected];
    if (!c) return;
    let middle = position.current;
    if (middle <= c.start_ms + 50 || middle >= c.end_ms - 50)
      middle = Math.round((c.start_ms + c.end_ms) / 2);
    if (middle <= c.start_ms || middle >= c.end_ms) return;
    const next = [...cues];
    next.splice(
      selected,
      1,
      { ...c, end_ms: middle },
      {
        ...c,
        id: `new-${crypto.randomUUID()}`,
        start_ms: middle,
        text: "",
        translation: "",
      },
    );
    change(next);
    setSelected(selected + 1);
    setOnlyUncertain(false);
    notify("已按播放位置拆成两句，请把后半句歌词移到新行", "info");
  };
  const merge = () => {
    if (!cues[selected + 1]) return;
    const a = cues[selected],
      b = cues[selected + 1],
      next = [...cues];
    next.splice(selected, 2, {
      ...a,
      end_ms: b.end_ms,
      text: `${a.text} ${b.text}`.trim(),
      translation: [a.translation, b.translation].filter(Boolean).join(" "),
      uncertain: a.uncertain || b.uncertain,
    });
    change(next);
  };
  function validate() {
    let end = 0;
    const seen = new Set();
    for (const [i, c] of cues.entries()) {
      const prior = track.cues.find((original) => original.id === c.id);
      const unchangedEmpty =
        prior?.text === "" &&
        (prior.translation || "") === "" &&
        c.text === "" &&
        (c.translation || "") === "" &&
        c.start_ms === prior.start_ms &&
        c.end_ms === prior.end_ms;
      if (!c.text.trim() && (c.text !== "" || !(c.uncertain || unchangedEmpty)))
        return `第 ${i + 1} 句的原语歌词为空，请补全或标记待复核`;
      if (
        !Number.isInteger(c.start_ms) ||
        !Number.isInteger(c.end_ms) ||
        c.start_ms < 0 ||
        c.end_ms <= c.start_ms ||
        c.end_ms > track.duration_ms
      )
        return `第 ${i + 1} 句的时间范围不正确`;
      if (c.start_ms < end) return `第 ${i + 1} 句与上一句重叠，请先调整时间`;
      if (seen.has(c.id)) return `第 ${i + 1} 句的标识重复`;
      seen.add(c.id);
      end = c.end_ms;
    }
    return "";
  }
  const prepareSubmit = () => {
    const message = validate();
    if (message) {
      notify(message, "info");
      return;
    }
    setSubmitOpen(true);
  };
  if (error)
    return (
      <div className="page-width">
        <Empty
          icon={CircleHelp}
          title="暂时打不开这个录音"
          text={error}
          action={() => load()}
          actionLabel="重新加载"
        />
      </div>
    );
  if (!track)
    return (
      <div className="loading-page">
        <LoaderCircle className="spin" /> 正在打开校对工作台…
      </div>
    );
  const selectedCue = cues[selected];
  return (
    <div className="page-width editor-page">
      <div className="breadcrumbs">
        <button onClick={() => navigate()}>
          <ArrowLeft size={14} />
          歌曲库
        </button>
        <span>/</span>
        <span>歌词与时间轴校对</span>
      </div>
      <div className="editor-title">
        <div className="editor-track-title">
          <Artwork track={track} large />
          <div>
            <div className="eyebrow muted">GAME RECORDING · {track.id}</div>
            <h1>{track.title}</h1>
            <p>
              {track.artist}
              <span>·</span>
              {fmt(track.duration_ms)}
              <span>·</span>修订 {track.revision}
            </p>
          </div>
        </div>
        <div className="editor-top-actions">
          <button
            className="button outline small"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(location.href);
                notify("已复制这份游戏录音的校对链接");
              } catch {
                notify("请复制浏览器地址栏中的链接分享", "info");
              }
            }}
          >
            <Copy size={15} />
            分享
          </button>
          <button
            className="button outline small"
            onClick={() => setHistoryOpen(true)}
          >
            <History size={15} />
            修订记录 {track.history.length > 0 && <b>{track.history.length}</b>}
          </button>
          <div className="dropdown-anchor">
            <button
              className="button outline small"
              onClick={() => setExportOpen(!exportOpen)}
              aria-expanded={exportOpen}
            >
              <ArrowDownToLine size={15} />
              导出
              <ChevronDown size={13} />
            </button>
            {exportOpen && (
              <div className="dropdown-menu">
                <a
                  href={`/api/tracks/${rid}/export?format=srt&bilingual=true`}
                  onClick={() => setExportOpen(false)}
                >
                  当前版本 · 双语 SRT
                </a>
                <a
                  href={`/api/tracks/${rid}/export?format=srt&bilingual=false`}
                  onClick={() => setExportOpen(false)}
                >
                  当前版本 · 原语 SRT
                </a>
                <a
                  href={`/api/tracks/${rid}/export?format=lrc`}
                  onClick={() => setExportOpen(false)}
                >
                  当前版本 · LRC
                </a>
                <button
                  onClick={() => {
                    saveFile(
                      {
                        id: rid,
                        base_revision: baseRevision,
                        baseline_id: baselineId,
                        review_policy: reviewPolicy,
                        cues,
                      },
                      `${rid}-draft.json`,
                    );
                    setExportOpen(false);
                  }}
                >
                  本机草稿 · JSON
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
      {(baseRevision !== track.revision ||
        baselineId !== (track.baseline_id || "") ||
        reviewPolicy !== (track.review_policy || "")) && (
        <div className="banner warning">
          这份草稿来自旧底稿、旧修订或旧复核范围。请先下载保存，再对照当前底稿整理。
          <button
            onClick={() =>
              saveFile(
                {
                  id: rid,
                  base_revision: baseRevision,
                  baseline_id: baselineId,
                  review_policy: reviewPolicy,
                  cues,
                },
                `${rid}-draft.json`,
              )
            }
          >
            下载草稿
          </button>
          <button
            onClick={() => {
              storage.remove(draftKey);
              load(false);
            }}
          >
            载入最新版
          </button>
        </div>
      )}
      <div
        className="editor-layout"
        onFocusCapture={(e) => {
          if (
            e.target.matches("input,textarea") &&
            e.target.closest(".cue-list,.timing-panel")
          )
            setFollowing(false);
        }}
      >
        <div className="editor-main">
          <AudioPlayer
            track={track}
            cues={cues}
            selected={selected}
            onSelect={resumeFollowing}
            onTiming={timing}
            controls={player}
            onPosition={followPosition}
            onPlaybackChange={(playing) => {
              setIsPlaying(playing);
              if (playing) resumeFollowing();
            }}
          />
          <LyricReference
            reference={track.lyric_reference}
            selected={selected}
            onUse={(text) => {
              if (!cues[selected]) return;
              update(selected, { text });
              notify(`已采用第 ${selected + 1} 句原词，时间保持不变`, "info");
            }}
          />
          <div className="lyrics-heading">
            <div>
              <h2>
                逐句校对 <span>{cues.length} 句</span>
              </h2>
              <p>
                {track.lyric_reference
                  ? "原词以外部来源为准，重点核对每句时间。"
                  : "听原音，改歌词。需要复核的句子用小旗标记。"}
              </p>
            </div>
            <div className="lyrics-heading-actions">
              <button
                className={`follow-button ${following ? "active" : ""}`}
                aria-pressed={following}
                onClick={() =>
                  following ? setFollowing(false) : resumeFollowing()
                }
              >
                <AudioLines size={14} />
                {following ? "跟随播放" : "恢复跟随"}
              </button>
              <label className="toggle-label">
                <input
                  type="checkbox"
                  checked={onlyUncertain}
                  onChange={(e) => {
                    setOnlyUncertain(e.target.checked);
                    setFollowing(false);
                  }}
                />
                只看待复核
              </label>
            </div>
          </div>
          <div className="lyrics-toolbar">
            <div>
              <button className="tool-button" onClick={add}>
                <Plus size={15} />
                插入一句
              </button>
              <button
                className="tool-button"
                onClick={split}
                disabled={!selectedCue}
              >
                <Scissors size={15} />
                拆句
              </button>
              <button
                className="tool-button"
                onClick={merge}
                disabled={!cues[selected + 1]}
              >
                <Merge size={15} />
                合并下一句
              </button>
            </div>
            <button
              className="tool-button"
              onClick={undo}
              disabled={!undoStack.length}
            >
              <Undo2 size={15} />
              撤销
            </button>
          </div>
          <div className="lyrics-column-head">
            <span>句号 / 时间</span>
            <span>原语歌词与中文译词</span>
            <span>待复核</span>
          </div>
          <div
            className="cue-list"
            ref={cueList}
            aria-label="可滚动歌词列表"
            tabIndex={0}
            onWheel={() => setFollowing(false)}
            onTouchMove={() => setFollowing(false)}
            onPointerDownCapture={() => setFollowing(false)}
          >
            {cues.map(
              (c, i) =>
                (!onlyUncertain || c.uncertain) && (
                  <div
                    key={c.id}
                    className={`cue-row ${selected === i ? "selected" : ""} ${playingCue === i ? "current" : ""} ${c.uncertain ? "uncertain" : ""}`}
                    data-cue-index={i}
                    aria-current={playingCue === i ? "true" : undefined}
                    onClick={() => select(i, false)}
                  >
                    <div className="cue-time">
                      <button
                        className="cue-play"
                        onClick={(e) => {
                          e.stopPropagation();
                          select(i);
                          player.current?.playCue(i);
                        }}
                        aria-label={`试听第 ${i + 1} 句`}
                      >
                        <span>{String(i + 1).padStart(2, "0")}</span>
                        {playingCue === i && isPlaying ? (
                          <AudioLines size={12} />
                        ) : (
                          <Play size={12} />
                        )}
                      </button>
                      <span>{fmt(c.start_ms, true)}</span>
                      <small>{fmt(c.end_ms, true)}</small>
                    </div>
                    <div className="cue-text">
                      <GrowingTextarea
                        className="original-input"
                        aria-label={`第 ${i + 1} 句原语歌词`}
                        value={c.text}
                        placeholder={c.uncertain ? "原词待补，听清后填写…" : "输入听到的原语歌词…"}
                        onFocus={() => setSelected(i)}
                        onChange={(e) => update(i, { text: e.target.value })}
                      />
                      <GrowingTextarea
                        className="translation-input"
                        aria-label={`第 ${i + 1} 句中文译词`}
                        value={c.translation}
                        placeholder="添加中文译词（可选）"
                        onFocus={() => setSelected(i)}
                        onChange={(e) =>
                          update(i, { translation: e.target.value })
                        }
                      />
                    </div>
                    <button
                      className={`flag-button ${c.uncertain ? "active" : ""}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        update(i, { uncertain: !c.uncertain });
                      }}
                      aria-label={`${c.uncertain ? "取消" : "标记"}第 ${i + 1} 句待复核`}
                      aria-pressed={c.uncertain}
                      title={c.uncertain ? "取消待复核标记" : "标记待复核"}
                    >
                      <Flag size={16} />
                    </button>
                    {selected === i && (
                      <div className="mobile-cue-timing">
                        <label>
                          开始（秒）
                          <input
                            aria-label={`第 ${i + 1} 句开始时间（秒）`}
                            type="number"
                            step="0.05"
                            value={(c.start_ms / 1000).toFixed(3)}
                            onChange={(e) =>
                              timing(
                                Math.round(Number(e.target.value) * 1000),
                                c.end_ms,
                              )
                            }
                          />
                        </label>
                        <label>
                          结束（秒）
                          <input
                            aria-label={`第 ${i + 1} 句结束时间（秒）`}
                            type="number"
                            step="0.05"
                            value={(c.end_ms / 1000).toFixed(3)}
                            onChange={(e) =>
                              timing(
                                c.start_ms,
                                Math.round(Number(e.target.value) * 1000),
                              )
                            }
                          />
                        </label>
                        <button onClick={() => mark("start")}>标记开始</button>
                        <button onClick={() => mark("end")}>标记结束</button>
                        <button
                          className="mobile-delete"
                          onClick={() => {
                            change(cues.filter((_, index) => index !== i));
                            setSelected(
                              Math.max(0, Math.min(i, cues.length - 2)),
                            );
                          }}
                        >
                          删除当前句
                        </button>
                      </div>
                    )}
                  </div>
                ),
            )}
          </div>
          {(!cues.length ||
            (onlyUncertain && !cues.some((c) => c.uncertain))) && (
            <Empty
              icon={cues.length ? CheckCheck : ListMusic}
              title={
                cues.length ? "没有标记待复核的句子" : "这个录音还没有歌词"
              }
              text={
                cues.length
                  ? "也可以逐句听一遍，确认文字和时间。"
                  : track.exclusion_reason || "先试听录音，再插入一句开始校对。"
              }
              action={!cues.length ? add : () => setOnlyUncertain(false)}
              actionLabel={!cues.length ? "插入第一句" : "查看全部歌词"}
            />
          )}
        </div>
        <aside className="editor-sidebar">
          <div className="timing-panel">
            <div className="panel-heading">
              <Clock3 size={17} />
              <h3>当前句时间</h3>
              {selectedCue && <span>第 {selected + 1} 句</span>}
            </div>
            {selectedCue ? (
              <>
                <div className="timing-inputs">
                  <label>
                    开始时间{" "}
                    <input
                      aria-label="当前句开始时间（秒）"
                      type="number"
                      min="0"
                      step="0.05"
                      value={(selectedCue.start_ms / 1000).toFixed(3)}
                      onChange={(e) =>
                        timing(
                          Math.round(Number(e.target.value) * 1000),
                          selectedCue.end_ms,
                        )
                      }
                    />
                    <small>秒</small>
                  </label>
                  <label>
                    结束时间{" "}
                    <input
                      aria-label="当前句结束时间（秒）"
                      type="number"
                      min="0"
                      step="0.05"
                      value={(selectedCue.end_ms / 1000).toFixed(3)}
                      onChange={(e) =>
                        timing(
                          selectedCue.start_ms,
                          Math.round(Number(e.target.value) * 1000),
                        )
                      }
                    />
                    <small>秒</small>
                  </label>
                </div>
                <button
                  className="button outline full"
                  onClick={() => mark("start")}
                >
                  在播放位置标记开始 <kbd>[</kbd>
                </button>
                <button
                  className="button outline full"
                  onClick={() => mark("end")}
                >
                  在播放位置标记结束 <kbd>]</kbd>
                </button>
                <div className="nudge-buttons">
                  <button
                    onClick={() =>
                      timing(selectedCue.start_ms - 50, selectedCue.end_ms - 50)
                    }
                  >
                    整句提前 0.05 秒
                  </button>
                  <button
                    onClick={() =>
                      timing(selectedCue.start_ms + 50, selectedCue.end_ms + 50)
                    }
                  >
                    整句延后 0.05 秒
                  </button>
                </div>
                <button
                  className="text-button danger"
                  onClick={() => {
                    change(cues.filter((_, i) => i !== selected));
                    setSelected(
                      Math.max(0, Math.min(selected, cues.length - 2)),
                    );
                  }}
                >
                  删除当前句
                </button>
              </>
            ) : (
              <p className="muted">先选择一句歌词。</p>
            )}
          </div>
          <div className="editor-help">
            <div className="panel-heading">
              <Headphones size={17} />
              <h3>听得更清楚一点</h3>
            </div>
            <p>
              反复听不清时，试试减速或切换分离人声。仍不确定，可以点小旗标记待复核。
            </p>
            <div className="shortcut-row">
              <kbd>空格</kbd>
              <span>播放 / 暂停</span>
            </div>
            <div className="shortcut-row">
              <span>
                <kbd>←</kbd> <kbd>→</kbd>
              </span>
              <span>后退 / 前进 2 秒</span>
            </div>
            <div className="source-note">
              <ShieldCheck size={14} />
              <span>所有时间都以这份游戏录音为准。</span>
            </div>
            {track.reference_url && (
              <a
                className="reference-link"
                href={track.reference_url}
                target="_blank"
                rel="noreferrer"
              >
                {track.lyric_reference ? "打开原词来源" : "查看原词参考来源"} <ArrowUpRight size={14} />
              </a>
            )}
          </div>
          <div className="draft-note">
            <span className="status-dot" />
            <span>
              {dirty
                ? saved
                  ? "草稿已保存在这台设备"
                  : "本机空间不足，请下载草稿"
                : "还没有未提交的修改"}
            </span>
          </div>
        </aside>
      </div>
      <VotePanel
        track={track}
        blocked={
          dirty ||
          baseRevision !== track.revision ||
          baselineId !== (track.baseline_id || "") ||
          reviewPolicy !== (track.review_policy || "")
        }
        notify={notify}
        onChange={(value) => {
          setTrack((previous) => ({
            ...previous,
            voting: value,
            vote_count: value.count,
            lyrics_checked: value.lyrics_checked,
            timing_checked: value.timing_checked,
            verification_source: value.verification_source,
          }));
          refresh();
        }}
      />
      <div className="editor-submit-bar">
        <div>
          <strong>
            {dirty
              ? `${changed} 处修改，准备好后交给大家复核`
              : "从你有把握的那一句开始"}
          </strong>
          <span>提交后进入审核，原版本会保留。</span>
        </div>
        <button
          className="button coral"
          disabled={!dirty}
          onClick={prepareSubmit}
        >
          <Send size={17} />
          提交修改 <ArrowRight size={16} />
        </button>
      </div>
      {submitOpen && (
        <SubmitDialog
          track={track}
          cues={cues}
          baseRevision={baseRevision}
          baselineId={baselineId}
          reviewPolicy={reviewPolicy}
          changed={changed}
          onClose={() => setSubmitOpen(false)}
          onSuccess={async () => {
            storage.remove(draftKey);
            setSubmitOpen(false);
            await load(false);
            refresh();
            notify("修改已提交，等待审核。谢谢你的认真倾听！");
          }}
        />
      )}
      {historyOpen && (
        <Modal title="修订与提交记录" onClose={() => setHistoryOpen(false)}>
          <p className="modal-intro">
            {track.source_label}。所有提交按具体游戏录音保存。
          </p>
          {!track.history.length && (
            <Empty
              icon={History}
              title="还没有人提交过修改"
              text="你可以成为这首歌的第一位贡献者。"
            />
          )}
          {track.history.map((s) => (
            <div className="history-item" key={s.id}>
              <span
                className={`badge ${s.status === "accepted" ? "green" : "neutral"}`}
              >
                {statuses[s.status]}
              </span>
              <strong>{s.author}</strong>
              <small>{relativeDate(s.created_at)}</small>
              {s.note && <p>{s.note}</p>}
              <button
                className="text-button"
                onClick={() => {
                  setHistoryOpen(false);
                  navigate(`review/${s.id}`);
                }}
              >
                查看修改 <ArrowUpRight size={14} />
              </button>
            </div>
          ))}
        </Modal>
      )}
    </div>
  );
}

function SubmitDialog({
  track,
  cues,
  baseRevision,
  baselineId,
  reviewPolicy,
  changed,
  onClose,
  onSuccess,
}) {
  const [author, setAuthor] = useState(storage.get("radiosub-author") || ""),
    [note, setNote] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await post(`/tracks/${track.id}/submissions`, {
        author: author.trim(),
        note,
        base_revision: baseRevision,
        baseline_id: baselineId,
        review_policy: reviewPolicy,
        cues,
      });
      storage.set("radiosub-author", author.trim());
      await onSuccess();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="提交这份认真倾听" onClose={busy ? () => {} : onClose}>
      <form onSubmit={submit}>
        <div className="submit-summary">
          <AudioLines size={24} />
          <div>
            <strong>{track.title}</strong>
            <span>
              {changed} 处修改 · 录音 {track.id}
            </span>
          </div>
        </div>
        <label className="field-label">
          贡献者昵称 <span>会随修改记录展示</span>
          <input
            value={author}
            maxLength="40"
            onChange={(e) => setAuthor(e.target.value)}
            placeholder="留下你的名字或昵称"
            required
          />
        </label>
        <label className="field-label">
          修改说明 <span>可选</span>
          <textarea
            value={note}
            maxLength="2000"
            rows="3"
            onChange={(e) => setNote(e.target.value)}
            placeholder="例如：调整了副歌的时间；第 8 句仍需要确认…"
          />
        </label>
        <p className="privacy-note">
          <ShieldCheck size={14} />
          只提交这首歌的文字和时间修改，等待审核后合入。
        </p>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="button coral full" disabled={busy || !author.trim()}>
          {busy ? (
            <LoaderCircle className="spin" size={17} />
          ) : (
            <Send size={17} />
          )}
          提交修改
        </button>
      </form>
    </Modal>
  );
}

function ReviewDesk({ reviewer, onLogin, notify, refresh }) {
  const [list, setList] = useState([]),
    [filter, setFilter] = useState("pending");
  const [selected, setSelected] = useState(location.hash.split("/")[2] || ""),
    [proposal, setProposal] = useState(null),
    [track, setTrack] = useState(null);
  const [note, setNote] = useState(""),
    [lyricsChecked, setLyricsChecked] = useState(false),
    [timingChecked, setTimingChecked] = useState(false);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [cueIndex, setCueIndex] = useState(0);
  const player = useRef(null);
  async function loadList() {
    try {
      setList(await api(`/submissions?status=${filter}`));
    } catch (e) {
      setError(e.message);
    }
  }
  useEffect(() => {
    loadList();
  }, [filter]);
  useEffect(() => {
    const value = location.hash.split("/")[2];
    if (value && value !== selected) setSelected(value);
  }, [location.hash]);
  async function loadProposal() {
    if (!selected) {
      setProposal(null);
      setTrack(null);
      return;
    }
    try {
      const data = await api(`/submissions/${selected}`),
        t = await api(`/tracks/${data.track_id}`);
      setProposal(data);
      setTrack(t);
      setNote("");
      setLyricsChecked(false);
      setTimingChecked(false);
      setCueIndex(0);
      setError("");
    } catch (e) {
      setError(e.message);
    }
  }
  useEffect(() => {
    loadProposal();
  }, [selected]);
  const decide = async (action) => {
    setBusy(true);
    setError("");
    try {
      await post(`/submissions/${selected}/review`, {
        action,
        note,
        lyrics_checked: lyricsChecked,
        timing_checked: timingChecked,
      });
      await Promise.all([loadList(), loadProposal(), refresh()]);
      notify(
        action === "accept" ? "已合入修订，当前版本已更新" : "已退回这份修改",
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const revert = async () => {
    setBusy(true);
    setError("");
    try {
      await post(`/submissions/${selected}/revert`);
      await Promise.all([loadList(), loadProposal(), refresh()]);
      notify("已撤回这次修订，记录仍然保留");
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  const differences = proposal
    ? diffCues(proposal.base_cues, proposal.cues)
    : [];
  return (
    <div className="page-width review-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow muted">LISTEN. COMPARE. CONFIRM.</div>
          <h1>让每一份修改，都被认真听见。</h1>
          <p>对照改动和游戏原音，再决定是否合入。</p>
        </div>
        {reviewer ? (
          <button
            className="button outline small"
            onClick={async () => {
              await post("/reviewer/logout");
              refresh();
              notify("已退出审核模式");
            }}
          >
            <LogOut size={15} />
            退出审核模式
          </button>
        ) : (
          <button className="button dark" onClick={onLogin}>
            <LockKeyhole size={16} />
            进入审核模式
          </button>
        )}
      </div>
      {error && (
        <div className="banner error" role="alert">
          {error}
        </div>
      )}
      <div className="review-layout">
        <aside className="review-list">
          <div className="review-filter">
            {[
              ["pending", "待审核"],
              ["accepted", "已合入"],
              ["all", "全部"],
            ].map(([key, label]) => (
              <button
                key={key}
                className={key === filter ? "active" : ""}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          {!list.length && (
            <div className="review-list-empty">
              <CheckCheck size={25} />
              <p>
                {filter === "pending"
                  ? "当前没有待审核的提交"
                  : "还没有修订记录"}
              </p>
              <span>贡献者提交修改后会出现在这里。</span>
            </div>
          )}
          {list.map((s) => (
            <button
              className={`submission-item ${selected === s.id ? "active" : ""}`}
              key={s.id}
              onClick={() => {
                setSelected(s.id);
                navigate(`review/${s.id}`);
              }}
            >
              <span
                className={`badge ${s.status === "accepted" ? "green" : "neutral"}`}
              >
                {statuses[s.status]}
              </span>
              <h3>{s.title}</h3>
              <p>
                {s.author} <span>· {relativeDate(s.created_at)}</span>
              </p>
              {s.note && <small>{s.note}</small>}
            </button>
          ))}
          {reviewer && (
            <a className="review-export" href="/api/export">
              <ArrowDownToLine size={16} />
              导出已合入或完整核对的字幕
            </a>
          )}
        </aside>
        <section className="review-detail">
          {!proposal || !track ? (
            <Empty
              icon={FileCheck2}
              title="选一份修改，开始复核"
              text="可以逐句试听，并比较文字和时间的变化。"
            />
          ) : (
            <>
              <div className="review-detail-heading">
                <div>
                  <span className="eyebrow muted">
                    录音 {proposal.track_id} · 基于修订 {proposal.base_revision}
                  </span>
                  <h2>{proposal.title}</h2>
                  <p>
                    {proposal.author} 提交了 {differences.length} 处修改
                  </p>
                </div>
                <button
                  className="text-button"
                  onClick={() => navigate(`song/${proposal.track_id}`)}
                >
                  打开歌曲 <ArrowUpRight size={15} />
                </button>
              </div>
              {proposal.note && (
                <div className="contributor-note">
                  <MessageSquare size={16} />
                  <p>{proposal.note}</p>
                </div>
              )}
              <AudioPlayer
                track={track}
                cues={proposal.cues}
                selected={cueIndex}
                onSelect={setCueIndex}
                controls={player}
                editable={false}
              />
              <div className="review-changes">
                {differences.map(({ before, after }, i) => (
                  <div className="diff-card" key={after?.id || before.id}>
                    <div className="diff-heading">
                      <span
                        className={`badge ${!before ? "green" : !after ? "orange" : "neutral"}`}
                      >
                        {!before
                          ? "新增一句"
                          : !after
                            ? "删除一句"
                            : "修改一句"}
                      </span>
                      <span>
                        {fmt((after || before).start_ms, true)} —{" "}
                        {fmt((after || before).end_ms, true)}
                      </span>
                      <button
                        className="text-button"
                        onClick={() => {
                          const index = proposal.cues.findIndex(
                            (c) => c.id === (after || before).id,
                          );
                          if (index >= 0) {
                            setCueIndex(index);
                            player.current?.playCue(index);
                          } else {
                            player.current?.seek(before.start_ms);
                            player.current?.toggle();
                          }
                        }}
                      >
                        <Play size={13} />
                        试听
                      </button>
                    </div>
                    <div className="diff-columns">
                      <div className="diff-before">
                        <small>修改前</small>
                        {before ? (
                          <>
                            <p>{before.text}</p>
                            {before.translation && (
                              <p className="translation">
                                {before.translation}
                              </p>
                            )}
                            <span>
                              {fmt(before.start_ms, true)} →{" "}
                              {fmt(before.end_ms, true)}{" "}
                              {before.uncertain ? " · 待复核" : ""}
                            </span>
                          </>
                        ) : (
                          <p className="muted">无</p>
                        )}
                      </div>
                      <div className="diff-after">
                        <small>修改后</small>
                        {after ? (
                          <>
                            <p>{after.text}</p>
                            {after.translation && (
                              <p className="translation">{after.translation}</p>
                            )}
                            <span>
                              {fmt(after.start_ms, true)} →{" "}
                              {fmt(after.end_ms, true)}{" "}
                              {after.uncertain ? " · 待复核" : ""}
                            </span>
                          </>
                        ) : (
                          <p className="muted">已删除</p>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              {proposal.status === "pending" ? (
                <div className="review-decision">
                  {(proposal.current_revision !== proposal.base_revision ||
                    (proposal.review_policy || "") !==
                      (track.review_policy || "")) && (
                    <div className="banner warning">
                      当前版本已有新修订或复核范围。这份提交需要对照当前版本整理后重提。
                    </div>
                  )}
                  {reviewer ? (
                    <>
                      <label className="field-label">
                        审核说明 <span>退回时建议说明需要改进的地方</span>
                        <textarea
                          rows="2"
                          maxLength="2000"
                          value={note}
                          onChange={(e) => setNote(e.target.value)}
                          placeholder="留下听音依据或需要进一步确认的地方…"
                        />
                      </label>
                      <div className="verification-checks">
                        <label>
                          <input
                            type="checkbox"
                            checked={lyricsChecked}
                            onChange={(e) => setLyricsChecked(e.target.checked)}
                          />
                          {track.lyric_reference ? "已按外部原词确认游戏中的演唱段落" : "已完整核对这首歌的歌词"}
                        </label>
                        <label>
                          <input
                            type="checkbox"
                            checked={timingChecked}
                            onChange={(e) => setTimingChecked(e.target.checked)}
                          />
                          已完整核对这首歌的时间轴
                        </label>
                        <p>只核对了本次改动时，保持这两项未勾选。</p>
                      </div>
                      <div className="decision-actions">
                        <button
                          className="button outline"
                          onClick={() => decide("reject")}
                          disabled={busy}
                        >
                          退回修改
                        </button>
                        <button
                          className="button dark"
                          onClick={() => decide("accept")}
                          disabled={
                            busy ||
                            proposal.current_revision !==
                              proposal.base_revision ||
                            (proposal.review_policy || "") !==
                              (track.review_policy || "")
                          }
                        >
                          {busy ? (
                            <LoaderCircle className="spin" size={17} />
                          ) : (
                            <Check size={17} />
                          )}
                          确认并合入
                        </button>
                      </div>
                    </>
                  ) : (
                    <div className="review-login-note">
                      <LockKeyhole size={17} />
                      <span>审核者登录后，可以合入或退回这份修改。</span>
                      <button className="text-button" onClick={onLogin}>
                        进入审核模式 <ArrowRight size={14} />
                      </button>
                    </div>
                  )}
                </div>
              ) : (
                <div className="review-result">
                  <span
                    className={`badge ${proposal.status === "accepted" ? "green" : "neutral"}`}
                  >
                    {statuses[proposal.status]}
                  </span>
                  <p>
                    {proposal.reviewer_note ||
                      (proposal.status === "accepted"
                        ? "这份修改已进入当前版本。"
                        : "修改记录已保留。")}
                  </p>
                  {reviewer &&
                    proposal.status === "accepted" &&
                    (proposal.review_policy || "") ===
                      (track.review_policy || "") &&
                    proposal.current_revision ===
                      proposal.accepted_revision && (
                      <button
                        className="text-button danger"
                        onClick={revert}
                        disabled={busy}
                      >
                        <RotateCcw size={14} />
                        撤回这次修订
                      </button>
                    )}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function Contributions() {
  const [list, setList] = useState(null),
    [error, setError] = useState("");
  useEffect(() => {
    api("/submissions?status=all")
      .then(setList)
      .catch((e) => setError(e.message));
  }, []);
  return (
    <div className="page-width activity-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow muted">EVERY CONTRIBUTION COUNTS</div>
          <h1>每一份认真倾听，都留下了痕迹。</h1>
          <p>这里记录大家为歌词和时间轴做出的修改。</p>
        </div>
        <Users size={45} strokeWidth={1.3} />
      </div>
      {error && <p className="form-error">{error}</p>}
      {list?.length === 0 && (
        <Empty
          icon={Headphones}
          title="第一份贡献，留给你"
          text="选一首喜欢的歌，改好一句，就能让这份歌词更准确。"
          action={() => navigate()}
          actionLabel="去歌曲库看看"
        />
      )}
      <div className="activity-list">
        {list?.map((s) => (
          <button
            key={s.id}
            className="activity-item"
            onClick={() => navigate(`review/${s.id}`)}
          >
            <span className="avatar">{s.author.slice(0, 1)}</span>
            <div>
              <strong>{s.author}</strong>
              <span>为《{s.title}》提交了修改</span>
              {s.note && <p>{s.note}</p>}
              <small>
                {relativeDate(s.created_at)} · 录音 {s.track_id}
              </small>
            </div>
            <span
              className={`badge ${s.status === "accepted" ? "green" : "neutral"}`}
            >
              {statuses[s.status]}
            </span>
            <ArrowUpRight size={18} />
          </button>
        ))}
      </div>
    </div>
  );
}
function Guide() {
  return (
    <div className="page-width guide-page">
      <div className="page-heading">
        <div>
          <div className="eyebrow muted">A FEW MINUTES. A BETTER LINE.</div>
          <h1>会听歌，就能帮上忙。</h1>
          <p>从你熟悉的歌开始，先校准一句时间。</p>
        </div>
        <Headphones size={48} strokeWidth={1.3} />
      </div>
      <div className="guide-steps">
        {[
          [
            Search,
            "01",
            "找到一首熟悉的歌",
            "按歌名、歌手或录音 ID 搜索。带有待复核小旗的句子，尤其需要有人仔细听一听。",
          ],
          [
            Headphones,
            "02",
            "按原词，校准游戏时间",
            "有外部原词时，以该来源作为文字基准，重点校对每句起止时间。点击句号旁试听，在波形上拖动边界；缺少原词的地方再帮助听写。",
          ],
          [
            Send,
            "03",
            "提交几句，也是一份贡献",
            "留下昵称和简短说明，提交修改。审核者会对照同一份游戏录音复核，通过后合入字幕。",
          ],
        ].map(([Icon, n, title, text]) => (
          <section className="guide-step" key={n}>
            <span className="guide-number">{n}</span>
            <Icon size={26} />
            <h2>{title}</h2>
            <p>{text}</p>
          </section>
        ))}
      </div>
      <div className="guide-details">
        <section>
          <h2>歌词和时间，以什么为准？</h2>
          <p>
            有网易云等外部原词时，以页面列出的来源作为文字基准，不必重新听写。对照游戏实际演唱的段落、重复和剪辑，重点保证每句开始和结束时间准确。外部歌词自带的时间不直接用于游戏录音；中文译词可以按需完善。
          </p>
          <h2>遇到拿不准的地方</h2>
          <p>
            点句子右边的小旗标记待复核，在提交说明里写下疑问。可以只修改你有把握的部分，不必强行补全听不清的词。
          </p>
          <h2>草稿与正式修订</h2>
          <p>
            编辑草稿自动保存在当前设备的浏览器中。提交后会保存在网站，进入审核。单首歌曲的“当前版本”导出包含尚未完整听校的底稿；审核台提供已经合入修订的打包导出。
          </p>
        </section>
        <aside>
          <h3>几个顺手的快捷键</h3>
          <div className="shortcut-row">
            <kbd>空格</kbd>
            <span>播放 / 暂停</span>
          </div>
          <div className="shortcut-row">
            <kbd>[</kbd>
            <span>在播放位置标记开始</span>
          </div>
          <div className="shortcut-row">
            <kbd>]</kbd>
            <span>在播放位置标记结束</span>
          </div>
          <div className="shortcut-row">
            <span>
              <kbd>←</kbd> <kbd>→</kbd>
            </span>
            <span>后退 / 前进 2 秒</span>
          </div>
          <p>输入歌词时，快捷键不会抢走键盘。</p>
          <button className="button dark full" onClick={() => navigate()}>
            挑一首歌开始 <ArrowUpRight size={16} />
          </button>
        </aside>
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
