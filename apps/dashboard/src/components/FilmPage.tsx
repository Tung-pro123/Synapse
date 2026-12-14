import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, MouseEvent } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  CalendarClock,
  CheckCircle2,
  Clapperboard,
  Clock,
  Eye,
  EyeOff,
  Film as FilmIcon,
  Headphones,
  History,
  KeyRound,
  LogOut,
  MessageCircle,
  Play,
  Radio,
  Search,
  Send,
  Sparkles,
  Trash2,
  User,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import './cinema.css';
import { API_BASE_URL, type UserProfile } from '../types';
import { apiFetch } from '../lib/api';
import { emptyFilmPreferences, filmGenres, recommendFilms, searchable } from '../lib/filmRecommendations';
import type { Film, FilmPreferences } from '../lib/filmRecommendations';

type Turn = {
  row_seq?: number;
  id: string;
  film: string;
  text: string;
  author?: string;
  author_id?: number;
  reply?: string | null;
  public_ai_status?: string;
  needs_private_support?: boolean;
  is_spoiler?: boolean;
  moderation_status?: string;
  content_version?: number;
  created_at?: string;
  escalation_status?: string | null;
  human_reply?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  failed?: boolean;
  parent_id?: string;
};

type EpisodeInfo = {
  episode_id: string;
  season: string;
  episode_number: string;
  episode_title: string;
  runtime_minutes: string;
  available_from: string;
  is_finale: string;
};

type ScheduleInfo = {
  schedule_id: string;
  episode_id: string;
  episode_number?: string;
  scheduled_release_at: string;
  channel?: string;
  announced_at?: string;
  valid_from?: string;
  valid_to?: string;
  note?: string;
};

type FilmDetailPayload = Film & {
  content_type?: string;
  subgenre?: string;
  language?: string;
  age_rating?: string;
  access_tier?: string;
  status?: string;
  episodes: EpisodeInfo[];
  schedules: ScheduleInfo[];
  watch_state?: {
    saved: boolean;
    position_seconds: number;
    duration_seconds: number;
  };
};

type ViewerSessionItem = {
  session_id: string;
  user_agent: string;
  expires_at: string;
  created_at: string;
};

const FEATURED_ARTWORK: Record<string, string> = {
  FILM001: '/cinema/peaks.webp',
  FILM002: '/cinema/cinema-night-hero.jpg',
  FILM003: '/cinema/city.webp',
  FILM004: '/cinema/coast.webp',
  FILM007: '/cinema/forest.webp',
};

const artworks = ['peaks', 'city', 'forest', 'coast', 'lake', 'sky'];
function artwork(film: Film) {
  if (FEATURED_ARTWORK[film.film_id]) {
    return FEATURED_ARTWORK[film.film_id];
  }
  const seed = Array.from(film.film_id).reduce((value, char) => (31 * value + char.charCodeAt(0)) >>> 0, 0);
  return '/cinema/' + artworks[seed % artworks.length] + '.webp';
}

function filmInLocation() {
  return new URLSearchParams(window.location.search).get('film');
}

function formatSeconds(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}:${String(rem).padStart(2, '0')}`;
}

export default function FilmPage({
  onLogout,
  canManage,
  viewerId,
  user,
  onUserUpdated,
  onOpenLiveRoom,
}: {
  onLogout: () => void;
  canManage: boolean;
  viewerId: number;
  user?: UserProfile;
  onUserUpdated?: (next: UserProfile) => void;
  onOpenLiveRoom?: (filmId?: string) => void;
}) {
  const [films, setFilms] = useState<Film[]>([]);
  const [status, setStatus] = useState('Đang tải danh mục phim…');
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(8);
  const [genre, setGenre] = useState('');
  const [catalogView, setCatalogView] = useState<'all' | 'saved'>('all');
  const [selected, select] = useState(filmInLocation);
  const [accountOpen, setAccountOpen] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusHeading = useRef(false);
  const film = films.find((item) => item.film_id === selected);

  useEffect(() => {
    const syncLocation = () => select(filmInLocation());
    window.addEventListener('popstate', syncLocation);
    return () => window.removeEventListener('popstate', syncLocation);
  }, []);

  useEffect(() => {
    if (focusHeading.current) {
      heading.current?.focus({ preventScroll: true });
      focusHeading.current = false;
    }
  }, [selected]);

  useEffect(() => {
    const controller = new AbortController();
    apiFetch(API_BASE_URL + '/api/films', { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error();
        const rows: Film[] = await res.json();
        setFilms(rows);
        setStatus(rows.length ? '' : 'Danh mục chưa có phim.');
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus('Không tải được danh mục. Hãy tải lại trang.');
      });
    return () => controller.abort();
  }, []);

  async function toggleSavedFilm(filmId: string, nextSaved: boolean) {
    setFilms((prev) => prev.map((f) => (f.film_id === filmId ? { ...f, saved: nextSaved } : f)));
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(filmId)}/watch-state`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ saved: nextSaved }),
      });
      if (!res.ok) throw new Error();
      toast.success(nextSaved ? 'Đã lưu phim vào danh sách xem sau' : 'Đã bỏ lưu phim');
    } catch {
      setFilms((prev) => prev.map((f) => (f.film_id === filmId ? { ...f, saved: !nextSaved } : f)));
      toast.error('Không cập nhật được danh sách yêu thích');
    }
  }

  function updateLocalWatchProgress(filmId: string, positionSeconds: number) {
    setFilms((prev) =>
      prev.map((f) => (f.film_id === filmId ? { ...f, position_seconds: positionSeconds } : f)),
    );
  }

  const savedCount = films.filter((f) => f.saved).length;
  const playableFilms = films.filter((f) => Boolean(f.video_url));
  const genres = Array.from(new Set(films.flatMap(filmGenres))).sort((a, b) => a.localeCompare(b, 'vi'));
  const searchTerm = searchable(query);
  const matches = films.filter((item) => {
    if (catalogView === 'saved' && !item.saved) return false;
    return searchable(item.title).includes(searchTerm) && (!genre || filmGenres(item).includes(genre));
  });

  function navigate(event: MouseEvent<HTMLAnchorElement>, nextFilm: string | null) {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey ||
      event.shiftKey
    ) {
      return;
    }
    event.preventDefault();
    if (nextFilm !== selected) {
      window.history.pushState(window.history.state, '', event.currentTarget.href);
      focusHeading.current = true;
      select(nextFilm);
    }
    window.scrollTo(0, 0);
  }

  return (
    <main className="cinema" id="cinema-home">
      <header className="cinema-header">
        <a className="cinema-brand" href="/phim" onClick={(event) => navigate(event, null)}>
          <Clapperboard aria-hidden="true" /> Synapse<span>Cinema</span>
        </a>

        <nav className="cinema-nav-links" aria-label="Điều hướng khán giả">
          <a
            className="cinema-library-link"
            href="/phim"
            aria-current={selected === null && catalogView === 'all' ? 'page' : undefined}
            onClick={(event) => {
              setCatalogView('all');
              navigate(event, null);
            }}
          >
            Kho phim
          </a>
          <button
            type="button"
            className="cinema-library-link"
            aria-current={selected === null && catalogView === 'saved' ? 'page' : undefined}
            onClick={() => {
              setCatalogView('saved');
              if (selected !== null) {
                window.history.pushState({}, '', '/phim');
                select(null);
              }
            }}
          >
            Đã lưu ({savedCount})
          </button>
          {onOpenLiveRoom && (
            <button
              type="button"
              className="cinema-library-link inline-flex items-center gap-1.5 text-amber-300"
              onClick={() => onOpenLiveRoom(selected || undefined)}
            >
              <Radio size={14} className="text-rose-400" /> Phòng chiếu Live
            </button>
          )}
        </nav>

        <div className="cinema-account">
          <button type="button" onClick={() => setAccountOpen(true)}>
            <User size={15} />
            {user?.username || 'Tài khoản'}
          </button>
          {canManage && <a href="/">Dashboard</a>}
          <button type="button" onClick={onLogout}>
            <LogOut size={15} />
            Đăng xuất
          </button>
        </div>
      </header>

      {selected !== null ? (
        <>
          <div className="cinema-detail-nav">
            <a href="/phim" onClick={(event) => navigate(event, null)}>
              <ArrowLeft size={16} aria-hidden="true" /> Về kho phim
            </a>
          </div>
          {film ? (
            <FilmDetail
              key={film.film_id}
              film={film}
              heading={heading}
              viewerId={viewerId}
              canManage={canManage}
              onToggleSave={toggleSavedFilm}
              onWatchProgress={updateLocalWatchProgress}
              onOpenLiveRoom={onOpenLiveRoom}
            />
          ) : (
            <section className="cinema-section">
              <h1 ref={heading} tabIndex={-1}>
                Chi tiết phim
              </h1>
              <p role="status">{status || 'Không tìm thấy phim này.'}</p>
            </section>
          )}
        </>
      ) : (
        <section id="catalog" className="cinema-section">
          <h1 ref={heading} tabIndex={-1}>
            {catalogView === 'saved' ? 'Phim đã lưu' : 'Kho phim'}
          </h1>

          {catalogView === 'all' && playableFilms.length > 0 && !query.trim() && !genre && (
            <div className="mt-5 mb-7 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="flex items-center gap-2 text-lg font-extrabold text-white">
                  <Play size={16} className="fill-amber-400 text-amber-400" /> Sẵn sàng phát ngay
                </h2>
              </div>
              <div className="cinema-grid">
                {playableFilms.slice(0, 4).map((item) => (
                  <FilmCard
                    key={`playable-${item.film_id}`}
                    film={item}
                    navigate={navigate}
                    onToggleSave={toggleSavedFilm}
                  />
                ))}
              </div>
            </div>
          )}

          {catalogView === 'all' && films.length > 0 && (
            <FilmRecommendations
              key={viewerId}
              films={films}
              genres={genres}
              viewerId={viewerId}
              navigate={navigate}
              onToggleSave={toggleSavedFilm}
            />
          )}

          <div className="cinema-tools">
            <h2>{catalogView === 'saved' ? `Phim đã lưu (${matches.length})` : 'Tất cả phim'}</h2>
            <div className="cinema-filters">
              <label>
                <Search size={16} />
                <input
                  aria-label="Tìm phim"
                  placeholder="Tìm theo tên phim…"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    setLimit(8);
                  }}
                />
              </label>
              <select
                aria-label="Lọc theo thể loại"
                value={genre}
                onChange={(e) => {
                  setGenre(e.target.value);
                  setLimit(8);
                }}
              >
                <option value="">Tất cả thể loại</option>
                {genres.map((g) => (
                  <option key={g}>{g}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="cinema-grid">
            {matches.slice(0, limit).map((item) => (
              <FilmCard key={item.film_id} film={item} navigate={navigate} onToggleSave={toggleSavedFilm} />
            ))}
          </div>

          {(status || !matches.length) && (
            <p role="status" className="cinema-empty mt-4">
              {status ||
                (catalogView === 'saved'
                  ? 'Chưa có phim đã lưu.'
                  : 'Không tìm thấy phim phù hợp.')}
            </p>
          )}
          {matches.length > limit && (
            <button className="cinema-more" onClick={() => setLimit((n) => n + 12)}>
              Xem thêm phim <ArrowRight size={15} />
            </button>
          )}
        </section>
      )}

      {accountOpen && (
        <ViewerAccountModal
          user={user}
          onClose={() => setAccountOpen(false)}
          onUserUpdated={onUserUpdated}
          onLoggedOut={onLogout}
        />
      )}
    </main>
  );
}

type FilmNavigation = (event: MouseEvent<HTMLAnchorElement>, nextFilm: string) => void;

function FilmCard({
  film,
  navigate,
  reason,
  onToggleSave,
}: {
  film: Film;
  navigate: FilmNavigation;
  reason?: string;
  onToggleSave?: (filmId: string, nextSaved: boolean) => void;
}) {
  return (
    <div className="cinema-grid-card">
      <a href={`/phim?film=${encodeURIComponent(film.film_id)}`} onClick={(event) => navigate(event, film.film_id)}>
        <span className="cinema-still">
          <img loading="lazy" src={artwork(film)} alt="" />
          <span className="cinema-card-badges">
            {film.video_url && <span className="cinema-pill-badge">Có video</span>}
            {typeof film.position_seconds === 'number' && film.position_seconds > 2 && (
              <span className="cinema-pill-badge">Đã xem {formatSeconds(film.position_seconds)}</span>
            )}
          </span>
        </span>
        <div className="cinema-card-body">
          <span className="cinema-card-title">{film.title}</span>
          <span className="cinema-card-meta">
            {film.genre}
            {film.runtime_minutes > 0 && ' · ' + film.runtime_minutes + ' phút'}
          </span>
          {reason && <span className="cinema-match">{reason}</span>}
        </div>
      </a>
      {onToggleSave && (
        <div className="cinema-card-actions">
          <span className="font-mono text-[11px]">{film.film_id}</span>
          <button
            type="button"
            onClick={() => onToggleSave(film.film_id, !film.saved)}
            className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold transition-colors ${
              film.saved ? 'text-amber-400 bg-amber-500/10' : 'text-slate-400 hover:text-white'
            }`}
            aria-label={film.saved ? 'Bỏ lưu phim' : 'Lưu phim xem sau'}
          >
            <Bookmark size={13} className={film.saved ? 'fill-amber-400' : ''} />
            {film.saved ? 'Đã lưu' : 'Lưu'}
          </button>
        </div>
      )}
    </div>
  );
}

function FilmRecommendations({
  films,
  genres,
  viewerId,
  navigate,
  onToggleSave,
}: {
  films: Film[];
  genres: string[];
  viewerId: number;
  navigate: FilmNavigation;
  onToggleSave: (filmId: string, nextSaved: boolean) => void;
}) {
  const storageKey = `synapse-film-preferences:${viewerId}`;
  const [preferences, setPreferences] = useState<FilmPreferences>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
      if (
        typeof saved?.description === 'string' &&
        typeof saved.genre === 'string' &&
        Number.isInteger(saved.maxMinutes) &&
        saved.maxMinutes >= 0 &&
        saved.maxMinutes <= 999
      ) {
        return saved;
      }
    } catch {
      /* Fallback to default empty prefs */
    }
    return emptyFilmPreferences;
  });
  const [draft, setDraft] = useState(preferences);
  const hasPreferences = Boolean(preferences.description || preferences.genre || preferences.maxMinutes);
  const matches = useMemo(
    () => (hasPreferences ? recommendFilms(films, preferences) : []),
    [films, hasPreferences, preferences],
  );

  function apply(next: FilmPreferences) {
    setPreferences(next);
    try {
      if (next.description || next.genre || next.maxMinutes) localStorage.setItem(storageKey, JSON.stringify(next));
      else localStorage.removeItem(storageKey);
    } catch {
      /* Ignore storage quota errors */
    }
  }

  return (
    <section className="cinema-recommendations" aria-labelledby="film-recommendation-heading">
      <h2 id="film-recommendation-heading">
        <Sparkles size={20} aria-hidden="true" /> Gợi ý đúng gu tối nay
      </h2>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          apply({ ...draft, description: draft.description.trim() });
        }}
      >
        <label className="cinema-preference-text">
          Bạn muốn xem gì?
          <input
            value={draft.description}
            maxLength={240}
            placeholder="Ví dụ: Phim bí ẩn dưới 90 phút"
            onChange={(event) => setDraft({ ...draft, description: event.target.value })}
          />
        </label>
        <label>
          Thể loại
          <select
            aria-label="Thể loại"
            value={draft.genre}
            onChange={(event) => setDraft({ ...draft, genre: event.target.value })}
          >
            <option value="">Bất kỳ</option>
            {genres.map((g) => (
              <option key={g}>{g}</option>
            ))}
          </select>
        </label>
        <label>
          Thời lượng tối đa
          <select
            aria-label="Thời lượng tối đa"
            value={draft.maxMinutes}
            onChange={(event) => setDraft({ ...draft, maxMinutes: Number(event.target.value) })}
          >
            <option value={0}>Bất kỳ</option>
            {[60, 90, 120, 150].map((minutes) => (
              <option key={minutes} value={minutes}>
                {minutes} phút
              </option>
            ))}
          </select>
        </label>
        <button
          type="submit"
          className="cinema-primary"
          disabled={!draft.description.trim() && !draft.genre && !draft.maxMinutes}
        >
          Gợi ý phim
        </button>
        {hasPreferences && (
          <button
            type="button"
            className="cinema-reset"
            onClick={() => {
              setDraft(emptyFilmPreferences);
              apply(emptyFilmPreferences);
            }}
          >
            Xóa gu xem
          </button>
        )}
      </form>
      <div aria-live="polite">
        {hasPreferences &&
          (matches.length > 0 ? (
            <div className="cinema-grid">
              {matches.map(({ film, reasons }) => (
                <FilmCard
                  key={film.film_id}
                  film={film}
                  navigate={navigate}
                  reason={reasons.join(' · ')}
                  onToggleSave={onToggleSave}
                />
              ))}
            </div>
          ) : (
            <p className="cinema-empty">
              Không tìm thấy phim phù hợp.
            </p>
          ))}
      </div>
    </section>
  );
}

function FilmDetail({
  film,
  heading,
  viewerId,
  canManage,
  onToggleSave,
  onWatchProgress,
  onOpenLiveRoom,
}: {
  film: Film;
  heading: React.RefObject<HTMLHeadingElement | null>;
  viewerId: number;
  canManage: boolean;
  onToggleSave: (filmId: string, nextSaved: boolean) => void;
  onWatchProgress: (filmId: string, pos: number) => void;
  onOpenLiveRoom?: (filmId?: string) => void;
}) {
  const player = useRef<HTMLVideoElement>(null);
  const lastSavedPosRef = useRef<number>(0);
  const resumedOnceRef = useRef<boolean>(false);
  const [videoError, setVideoError] = useState(false);
  const [supportOpen, setSupportOpen] = useState(false);
  const [detail, setDetail] = useState<FilmDetailPayload | null>(null);
  const [activeEpId, setActiveEpId] = useState<string>('');

  useEffect(() => {
    const controller = new AbortController();
    resumedOnceRef.current = false;
    apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(film.film_id)}`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) return;
        const data: FilmDetailPayload = await res.json();
        setDetail(data);
        if (data.episodes.length > 0) setActiveEpId(data.episodes[0].episode_id);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [film.film_id]);

  const effectiveVideoUrl = detail?.video_url ?? film.video_url;
  const savedFlag = detail?.watch_state?.saved ?? Boolean(film.saved);
  const resumePos = detail?.watch_state?.position_seconds ?? film.position_seconds ?? 0;

  async function saveProgress(force = false) {
    const el = player.current;
    if (!el || !Number.isFinite(el.currentTime)) return;
    const pos = Math.round(el.currentTime * 10) / 10;
    const dur = Number.isFinite(el.duration) ? Math.round(el.duration * 10) / 10 : 0;
    if (!force && Math.abs(pos - lastSavedPosRef.current) < 3) return;
    lastSavedPosRef.current = pos;
    onWatchProgress(film.film_id, pos);
    await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(film.film_id)}/watch-state`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ position_seconds: pos, duration_seconds: dur }),
    }).catch(() => {});
  }

  return (
    <>
      <section className="cinema-hero" aria-labelledby="film-title">
        <div className="cinema-feature">
          <div className="cinema-meta">
            <span>{film.genre}</span>
            {film.runtime_minutes > 0 && (
              <span>
                <Clock size={14} aria-hidden="true" /> {film.runtime_minutes} phút
              </span>
            )}
            {detail?.access_tier && <span>Gói {detail.access_tier}</span>}
            {detail?.age_rating && <span>{detail.age_rating}</span>}
          </div>
          <h1 id="film-title" ref={heading} tabIndex={-1}>
            {film.title}
          </h1>
          <p>{detail?.synopsis || film.synopsis}</p>
          <div className="cinema-actions">
            {effectiveVideoUrl && (
              <a
                className="cinema-primary"
                href="#player"
                onClick={() => void player.current?.play().catch(() => {})}
              >
                <Play size={16} className="fill-current" aria-hidden="true" />
                {resumePos > 2 ? `Xem tiếp (${formatSeconds(resumePos)})` : 'Xem phim ngay'}
              </a>
            )}
            <button
              type="button"
              className="cinema-secondary-btn"
              aria-pressed={savedFlag}
              onClick={() => onToggleSave(film.film_id, !savedFlag)}
            >
              <Bookmark size={15} className={savedFlag ? 'fill-current' : ''} />
              {savedFlag ? 'Đã lưu xem sau' : 'Lưu xem sau'}
            </button>
            {onOpenLiveRoom && (
              <button
                type="button"
                className="cinema-secondary-btn"
                onClick={() => onOpenLiveRoom(film.film_id)}
              >
                <Radio size={15} className="text-rose-400" /> Phòng xem chung
              </button>
            )}
            <a className="cinema-secondary-btn" href="#discussion">
              <MessageCircle size={15} aria-hidden="true" /> Thảo luận
            </a>
          </div>
        </div>

        <div className="cinema-hero-media">
          <img src={artwork(film)} alt={film.title} className="cinema-backdrop" />
        </div>
      </section>

      {effectiveVideoUrl && (
        <section className="cinema-section cinema-detail" aria-label="Trình phát phim">
          <video
            ref={player}
            id="player"
            controls
            playsInline
            preload="metadata"
            aria-label={film.title}
            src={effectiveVideoUrl}
            onError={() => setVideoError(true)}
            onLoadedMetadata={() => {
              setVideoError(false);
              const el = player.current;
              if (el && !resumedOnceRef.current && resumePos > 1 && resumePos < (el.duration || 9999) - 1) {
                el.currentTime = resumePos;
                resumedOnceRef.current = true;
              }
            }}
            onTimeUpdate={() => void saveProgress(false)}
            onPause={() => void saveProgress(true)}
            onEnded={() => void saveProgress(true)}
          />
          {videoError && (
            <p role="status" className="cinema-video-error">
              Chưa phát được video.{' '}
              <button type="button" onClick={() => player.current?.load()}>
                Tải lại video
              </button>
            </p>
          )}
        </section>
      )}

      {detail && (detail.episodes.length > 0 || detail.schedules.length > 0) && (
        <section className="cinema-section cinema-detail" aria-label="Tập phim và lịch phát sóng">
          <div className="flex items-center gap-2 mb-3">
            <CalendarClock size={18} className="text-amber-400" />
            <h2>Tập phim &amp; Lịch phát sóng</h2>
          </div>

          {detail.episodes.length > 0 && (
            <div className="flex flex-wrap gap-2 mb-5">
              {detail.episodes.map((ep) => (
                <button
                  key={ep.episode_id}
                  type="button"
                  onClick={() => setActiveEpId(ep.episode_id)}
                  className={`rounded-xl border px-3.5 py-2 text-xs font-semibold transition-colors ${
                    activeEpId === ep.episode_id
                      ? 'border-amber-400 bg-amber-500/15 text-amber-200'
                      : 'border-slate-700 bg-slate-900 text-slate-300 hover:border-slate-500'
                  }`}
                >
                  Tập {ep.episode_number}
                  {ep.episode_title ? ` · ${ep.episode_title}` : ''}
                  {ep.is_finale === '1' || ep.is_finale.toLowerCase() === 'true' ? ' (Tập cuối)' : ''}
                </button>
              ))}
            </div>
          )}

          {detail.schedules.length > 0 && (
            <div className="cinema-schedule-grid">
              {detail.schedules.slice(0, 6).map((s) => (
                <div key={s.schedule_id} className="cinema-schedule-card">
                  <div className="text-xs font-bold text-amber-400">
                    {s.episode_number ? `Tập ${s.episode_number} · ` : ''}
                    {s.channel || 'LumaPlay'}
                  </div>
                  <div className="mt-1 text-sm font-semibold text-white">{s.scheduled_release_at}</div>
                  <div className="mt-1 text-xs text-slate-400">
                    {s.announced_at ? `Công bố: ${s.announced_at}` : 'Lịch chính thức'}
                    {s.note ? ` · ${s.note}` : ''}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <section className="cinema-section cinema-detail" id="discussion" aria-labelledby="discussion-title">
        <h2 id="discussion-title">Bình luận</h2>
        <FilmDiscussion
          key={film.film_id}
          selected={film.film_id}
          viewerId={viewerId}
          canManage={canManage}
          onOpenSupport={() => setSupportOpen(true)}
        />
      </section>

      <SupportChatWidget
        key={`support-${film.film_id}`}
        filmId={film.film_id}
        filmTitle={film.title}
        open={supportOpen}
        onToggle={() => setSupportOpen((v) => !v)}
        onClose={() => setSupportOpen(false)}
      />
    </>
  );
}

function FilmDiscussion({
  selected,
  viewerId,
  canManage,
  onOpenSupport,
}: {
  selected: string;
  viewerId: number;
  canManage: boolean;
  onOpenSupport: () => void;
}) {
  const mode = 'comments' as const;
  const [parent, setParent] = useState<Turn | null>(null);
  const [reportTarget, setReportTarget] = useState('');
  const [editingId, setEditingId] = useState('');
  const [editingText, setEditingText] = useState('');
  const [editingSpoiler, setEditingSpoiler] = useState(false);
  const [draftSpoiler, setDraftSpoiler] = useState(false);
  const [revealedSpoilers, setRevealedSpoilers] = useState<Record<string, boolean>>({});
  const [hasMore, setHasMore] = useState(false);
  const [oldestRowid, setOldestRowid] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const composer = useRef<HTMLTextAreaElement>(null);

  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [history, setHistory] = useState<Record<string, Turn[]>>({});
  const [historyError, setHistoryError] = useState('');
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const writeVersion = useRef(0);
  const olderIds = useRef(new Set<string>());

  async function loadOlderComments() {
    if (!oldestRowid || mode !== 'comments') return;
    const version = writeVersion.current;
    try {
      const response = await apiFetch(
        `${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments?before_rowid=${oldestRowid}&limit=50`,
      );
      if (!response.ok) return;
      const older: Omit<Turn, 'film'>[] = await response.json();
      if (writeVersion.current !== version) return;
      for (const row of older) olderIds.current.add(row.id);
      setHasMore(response.headers.get('X-Has-More') === 'true');
      const nextOldest = Number(response.headers.get('X-Oldest-Rowid') || 0);
      if (nextOldest > 0) setOldestRowid(nextOldest);
      if (older.length > 0) {
        setHistory((prev) => {
          const cur = prev[selected] ?? [];
          const existingIds = new Set(cur.map((c) => c.id));
          const merged = [
            ...older.filter((o) => !existingIds.has(o.id)).map((o) => ({ ...o, film: selected })),
            ...cur,
          ];
          return { ...prev, [selected]: merged };
        });
      }
    } catch {
      toast.error('Chưa tải thêm được bình luận cũ');
    }
  }

  async function saveEdit(id: string) {
    const cleaned = editingText.trim();
    if (!cleaned) return;
    try {
      const response = await apiFetch(
        `${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments/${encodeURIComponent(id)}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: cleaned, is_spoiler: editingSpoiler }),
        },
      );
      if (!response.ok) throw new Error();
      const updated = await response.json();
      writeVersion.current += 1;
      setHistory((prev) => ({
        ...prev,
        [selected]: (prev[selected] ?? []).map((item) =>
          item.id === id
            ? {
                ...item,
                text: cleaned,
                is_spoiler: updated.is_spoiler,
                reply: updated.reply_text ?? null,
                public_ai_status: updated.public_ai_status,
                needs_private_support: updated.needs_private_support,
              }
            : item,
        ),
      }));
      setEditingId('');
      setEditingText('');
      setNotice('Đã cập nhật bình luận.');
    } catch {
      setNotice('Chưa sửa được bình luận. Bạn có thể thử lại.');
    }
  }

  async function removeComment(id: string) {
    try {
      const response = await apiFetch(
        `${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments/${encodeURIComponent(id)}`,
        { method: 'DELETE' },
      );
      if (!response.ok) throw new Error();
      writeVersion.current += 1;
      setHistory((prev) => ({
        ...prev,
        [selected]: (prev[selected] ?? []).filter((item) => item.id !== id),
      }));
      setNotice('Đã xóa bình luận.');
    } catch {
      setNotice('Không xóa được bình luận.');
    }
  }

  async function report(id: string, reason: string) {
    try {
      const response = await apiFetch(
        `${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments/${encodeURIComponent(id)}/report`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reason }),
        },
      );
      if (!response.ok) throw new Error();
      setReportTarget('');
      setNotice('Đã nhận báo cáo của bạn.');
    } catch {
      setNotice('Chưa gửi được báo cáo. Bạn có thể thử lại.');
    }
  }

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    let fetching = false;
    const refresh = async () => {
      if (fetching) return;
      fetching = true;
      const version = writeVersion.current;
      await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/${mode}`, {
        signal: controller.signal,
      })
        .then(async (response) => {
          if (!response.ok) throw new Error();
          const rows: Omit<Turn, 'film'>[] = await response.json();
          if (!controller.signal.aborted && writeVersion.current === version) {
            setHistoryError('');
            if (mode === 'comments') {
              if (olderIds.current.size === 0) setHasMore(response.headers.get('X-Has-More') === 'true');
              const oldest = Number(response.headers.get('X-Oldest-Rowid') || 0);
              if (oldest > 0 && olderIds.current.size === 0) setOldestRowid(oldest);
            }
            setHistory((previous) => ({
              ...previous,
              [selected]: [
                ...(previous[selected] ?? []).filter((row) =>
                  olderIds.current.has(row.id) && row.row_seq != null
                  && rows[0]?.row_seq != null && row.row_seq < rows[0].row_seq),
                ...rows.map((row) => ({ ...row, film: selected })),
              ],
            }));
          }
        })
        .catch(() => {
          if (!controller.signal.aborted) setHistoryError('Chưa tải được lịch sử trao đổi.');
        })
        .finally(() => {
          fetching = false;
        });
    };
    void refresh();
    const pollMs = mode === 'comments' ? 3000 : 5000;
    const interval = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, pollMs);
    return () => {
      controller.abort();
      window.clearInterval(interval);
    };
  }, [selected, mode]);

  async function send(turn: Turn) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setTurns((prev) => [...prev.filter((item) => item.id !== turn.id), turn]);
    setDraft('');
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(turn.film)}/${mode}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          request_id: turn.id,
          text: turn.text,
          parent_id: turn.parent_id,
          ...(mode === 'comments' ? { is_spoiler: Boolean(turn.is_spoiler) } : {}),
        }),
      });
      if (!response.ok) throw new Error();
      const data = await response.json();
      writeVersion.current += 1;
      const saved: Turn = {
        ...turn,
        id: data.id,
        text: data.text ?? turn.text,
        content_version: data.content_version,
        author: data.author,
        author_id: viewerId,
        reply: data.reply_text ?? null,
        public_ai_status: data.public_ai_status,
        needs_private_support: data.needs_private_support,
        is_spoiler: data.is_spoiler ?? turn.is_spoiler,
      };
      setHistory((prev) => {
        const rows = prev[turn.film] ?? [];
        const current = rows.find((item) => item.id === saved.id);
        if (current && (current.content_version ?? 0) > (saved.content_version ?? 0)) return prev;
        return {
          ...prev,
          [turn.film]: current
            ? rows.map((item) => item.id === saved.id ? { ...current, ...saved } : item)
            : [...rows, saved],
        };
      });
      setTurns((prev) => prev.filter((item) => item.id !== turn.id));
    } catch {
      setTurns((prev) => prev.map((item) => (item.id === turn.id ? { ...item, failed: true } : item)));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  const allItems = [...(history[selected] ?? []), ...turns.filter((t) => t.film === selected)];

  return (
    <div className="cinema-thread">
      <h3 className="sr-only">Bình luận</h3>
      {historyError && <p role="status">{historyError}</p>}
      {notice && (
        <p role="status" className="mb-3 text-sm text-amber-300">
          {notice}
        </p>
      )}
      {mode === 'comments' && hasMore && (
        <button
          type="button"
          onClick={() => void loadOlderComments()}
          className="mb-4 inline-flex items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2 text-xs font-semibold text-amber-300 hover:border-amber-400"
        >
          <History size={14} /> Xem bình luận cũ hơn
        </button>
      )}
      {!historyError && allItems.length === 0 && (
        <p className="cinema-empty">Chưa có bình luận nào.</p>
      )}

      <div aria-live="polite">
        {allItems.map((t) => {
          const isSpoilerHidden =
            mode === 'comments' &&
            (Boolean(t.is_spoiler) || t.moderation_status === 'hidden_spoiler') &&
            !revealedSpoilers[t.id];

          return (
            <article key={t.id} data-comment-id={t.id} className="cinema-comment-card">
              {t.parent_id && (
                <blockquote className="mb-2 truncate text-xs">
                  Trả lời ·{' '}
                  {history[selected]?.find((item) => item.id === t.parent_id)?.text ?? 'Bình luận trước'}
                </blockquote>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 mb-1.5">
                {t.author && <strong className="text-sm font-bold text-white">{t.author}</strong>}
                {(t.is_spoiler || t.moderation_status === 'hidden_spoiler') && (
                  <span className="rounded bg-amber-500/20 px-2 py-0.5 text-[11px] font-semibold text-amber-300 border border-amber-500/30">
                    Spoiler
                  </span>
                )}
              </div>

              {isSpoilerHidden ? (
                <div className="cinema-spoiler-box">
                  <span className="inline-flex items-center gap-1.5">
                    <EyeOff size={14} /> Ẩn vì có Spoiler
                  </span>
                  <button
                    type="button"
                    onClick={() => setRevealedSpoilers((prev) => ({ ...prev, [t.id]: true }))}
                    className="inline-flex items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/15 px-2.5 py-1 text-xs font-bold text-amber-200 hover:bg-amber-500/25"
                  >
                    <Eye size={13} /> Bấm để xem
                  </button>
                </div>
              ) : (
                <p className="break-words text-[15px] text-slate-100">{t.text}</p>
              )}

              {!isSpoilerHidden && t.public_ai_status === 'pending' && (
                <div className="cinema-answer" role="status">Synapse đang phân tích…</div>
              )}
              {!isSpoilerHidden && t.reply && (
                <div className="cinema-answer">
                  <strong>Synapse AI</strong>
                  <p className="text-slate-200">{t.reply}</p>
                  {t.needs_private_support && (
                    <button
                      type="button"
                      onClick={onOpenSupport}
                      className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-bold text-slate-950 hover:bg-amber-400"
                    >
                      <Headphones size={13} /> Mở hỗ trợ
                    </button>
                  )}
                </div>
              )}

              {(t.failed || turns.includes(t)) && (
                <p className="mt-1.5 text-xs text-slate-400">
                  {t.failed ? 'Gửi chưa thành công.' : 'Đang gửi…'}
                </p>
              )}

              {mode === 'comments' && t.author && (
                <div className="mt-2.5 flex flex-wrap items-center gap-4 text-xs">
                  <button
                    type="button"
                    className="cinema-link-btn"
                    onClick={() => {
                      setParent(t);
                      composer.current?.focus();
                    }}
                  >
                    Trả lời
                  </button>
                  {t.author_id === viewerId && (
                    <button
                      type="button"
                      className="cinema-link-btn"
                      onClick={() => {
                        setEditingId(t.id);
                        setEditingText(t.text);
                        setEditingSpoiler(Boolean(t.is_spoiler));
                        setNotice('');
                      }}
                    >
                      Sửa
                    </button>
                  )}
                  {(t.author_id === viewerId || canManage) && (
                    <button
                      type="button"
                      className="cinema-link-btn inline-flex items-center gap-1 text-rose-400!"
                      onClick={() => void removeComment(t.id)}
                    >
                      <Trash2 size={12} /> Xóa
                    </button>
                  )}
                  <button
                    type="button"
                    className="cinema-link-btn"
                    onClick={() => {
                      setReportTarget(reportTarget === t.id ? '' : t.id);
                      setNotice('');
                    }}
                  >
                    Báo cáo
                  </button>
                  {reportTarget === t.id && (
                    <select
                      aria-label="Lý do báo cáo"
                      className="px-2 py-1 text-xs"
                      value=""
                      onChange={(e) => void report(t.id, e.target.value)}
                    >
                      <option disabled value="">
                        Chọn lý do
                      </option>
                      <option value="spoiler">Tiết lộ nội dung</option>
                      <option value="spam">Spam</option>
                      <option value="abuse">Quấy rối</option>
                      <option value="other">Khác</option>
                    </select>
                  )}
                </div>
              )}

              {mode === 'comments' && editingId === t.id && (
                <div className="mt-3 space-y-2 rounded-xl border border-slate-700 bg-slate-950 p-3">
                  <input
                    aria-label="Nội dung chỉnh sửa"
                    className="w-full px-3 py-2 text-sm"
                    maxLength={500}
                    value={editingText}
                    onChange={(e) => setEditingText(e.target.value)}
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={editingSpoiler}
                        onChange={(e) => setEditingSpoiler(e.target.checked)}
                        className="accent-amber-500"
                      />
                      Đánh dấu Spoiler
                    </label>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className="rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-bold text-slate-950"
                        onClick={() => void saveEdit(t.id)}
                      >
                        Lưu sửa
                      </button>
                      <button
                        type="button"
                        className="text-xs text-slate-400 underline px-2"
                        onClick={() => setEditingId('')}
                      >
                        Hủy
                      </button>
                    </div>
                  </div>
                </div>
              )}

              {t.failed && (
                <button
                  type="button"
                  disabled={busy}
                  className="mt-2 text-xs underline text-amber-300"
                  onClick={() => void send({ ...t, failed: false })}
                >
                  Thử lại
                </button>
              )}
            </article>
          );
        })}
      </div>

      <form
        className="mt-5 space-y-3 rounded-2xl border border-slate-800 bg-[#121725] p-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim() && !busy) {
            void send({
              id: crypto.randomUUID(),
              film: selected,
              text: draft.trim(),
              parent_id: parent?.id,
              is_spoiler: mode === 'comments' ? draftSpoiler : false,
            });
            setParent(null);
            setDraftSpoiler(false);
          }
        }}
      >
        {parent && (
          <p className="text-xs text-amber-300 flex items-center justify-between">
            <span>Đang trả lời @{parent.author}</span>
            <button type="button" className="underline" onClick={() => setParent(null)}>
              Hủy
            </button>
          </p>
        )}
        <textarea
          ref={composer}
          aria-label="Bình luận"
          className="w-full p-3 text-sm"
          rows={3}
          placeholder="Viết bình luận…"
          maxLength={500}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label className="inline-flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={draftSpoiler}
              onChange={(e) => setDraftSpoiler(e.target.checked)}
              className="accent-amber-500 h-4 w-4"
            />
            Có Spoiler
          </label>
          <button type="submit" disabled={busy || !draft.trim()} className="disabled:opacity-50">
            Đăng bình luận
          </button>
        </div>
      </form>
    </div>
  );
}

function SupportChatWidget({
  filmId,
  filmTitle,
  open,
  onToggle,
  onClose,
}: {
  filmId: string;
  filmTitle: string;
  open: boolean;
  onToggle: () => void;
  onClose: () => void;
}) {
  const [messages, setMessages] = useState<Turn[]>([]);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [loadError, setLoadError] = useState('');
  const endRef = useRef<HTMLDivElement>(null);
  const pendingSend = useRef<{ requestId: string; text: string } | null>(null);
  const sendController = useRef<AbortController | null>(null);
  const sendRevision = useRef(0);

  useEffect(() => () => sendController.current?.abort(), [filmId]);

  useEffect(() => {
    if (!open || !filmId) return;
    const controller = new AbortController();
    let polling = false;
    const fetchSupport = async () => {
      if (polling || sendController.current) return;
      polling = true;
      const revision = sendRevision.current;
      try {
        const res = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(filmId)}/support`, {
          signal: controller.signal,
        });
        if (!res.ok) throw new Error();
        const rows: Omit<Turn, 'film'>[] = await res.json();
        if (!controller.signal.aborted && revision === sendRevision.current) {
          setLoadError('');
          const serverMessages = rows.map((row) => ({ ...row, film: filmId }));
          const serverIds = new Set(serverMessages.map((message) => message.id));
          setMessages((previous) => [...serverMessages, ...previous.filter((message) => !serverIds.has(message.id))]);
        }
      } catch {
        if (!controller.signal.aborted) setLoadError('Chưa tải được lịch sử hỗ trợ.');
      } finally {
        polling = false;
      }
    };
    void fetchSupport();
    const timer = window.setInterval(() => {
      if (!document.hidden) void fetchSupport();
    }, 4500);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [filmId, open]);

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages.length, open]);

  async function sendSupport(e: FormEvent) {
    e.preventDefault();
    const cleaned = draft.trim();
    if (!cleaned || sendController.current) return;
    const requestId = pendingSend.current?.text === cleaned ? pendingSend.current.requestId : crypto.randomUUID();
    const controller = new AbortController();
    pendingSend.current = { requestId, text: cleaned };
    sendController.current = controller;
    sendRevision.current += 1;
    setSending(true);
    setDraft('');
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(filmId)}/support`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: requestId, text: cleaned }),
        signal: controller.signal,
      });
      if (!res.ok) throw new Error();
      const data = await res.json();
      if (controller.signal.aborted) return;
      pendingSend.current = null;
      setMessages((prev) => [
        ...prev.filter((m) => m.id !== data.id),
        { id: data.id, film: filmId, text: cleaned, reply: data.reply_text },
      ]);
    } catch {
      if (!controller.signal.aborted) {
        toast.error('Không gửi được yêu cầu hỗ trợ. Vui lòng thử lại.');
        setDraft((current) => current || cleaned);
      }
    } finally {
      sendController.current = null;
      if (!controller.signal.aborted) setSending(false);
    }
  }

  return (
    <>
      {open && (
        <section
          role="dialog"
          aria-label="Hỗ trợ"
          className="fixed bottom-24 right-5 sm:right-6 z-40 w-[380px] max-w-[calc(100vw-2.5rem)] rounded-2xl border border-[#242D42] bg-[#121725] text-slate-100 shadow-[0_24px_64px_rgba(0,0,0,0.65)] flex flex-col overflow-hidden"
        >
          <header className="flex items-center justify-between gap-2 border-b border-[#242D42] bg-[#0B0F19] px-4 py-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[#F59E0B] text-[#0B0F19]">
                <Headphones size={16} />
              </span>
              <div className="min-w-0">
                <h3 className="font-display text-sm font-bold text-white truncate">
                  Hỗ trợ
                </h3>
                <p className="text-[11px] text-slate-400 truncate">
                  {filmTitle}
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
              aria-label="Đóng"
            >
              <X size={16} />
            </button>
          </header>

          <div className="h-[340px] overflow-y-auto p-4 space-y-3 text-xs">
            {loadError && <p className="text-amber-300">{loadError}</p>}
            {!loadError && messages.length === 0 && (
              <div className="rounded-xl border border-[#242D42] bg-[#0B0F19] p-3.5 text-slate-300">
                <p className="font-semibold text-white">Xin chào! Bạn cần hỗ trợ gì?</p>
              </div>
            )}

            {messages.map((m) => (
              <div key={m.id} className="space-y-2">
                <div className="ml-auto max-w-[85%] rounded-2xl bg-[#1E293B] px-3.5 py-2.5 text-slate-100 break-words">
                  {m.text}
                </div>
                {m.reply && (
                  <div className="mr-auto max-w-[90%] rounded-2xl border border-amber-500/30 bg-[#0B0F19] px-3.5 py-2.5 text-slate-200 break-words">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-amber-400 mb-1">
                      Synapse AI
                    </div>
                    {m.reply}
                  </div>
                )}
                {m.human_reply && (
                  <div className="mr-auto max-w-[92%] rounded-2xl border border-emerald-500/40 bg-emerald-950/60 px-3.5 py-2.5 text-emerald-50 break-words">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-emerald-300 mb-1">
                      Nhân viên hỗ trợ {m.reviewed_by ? `(${m.reviewed_by})` : ''} · Đã phản hồi
                    </div>
                    {m.human_reply}
                  </div>
                )}
              </div>
            ))}
            <div ref={endRef} />
          </div>

          <form
            onSubmit={(e) => void sendSupport(e)}
            className="border-t border-[#242D42] bg-[#0B0F19] p-3 flex items-center gap-2"
          >
            <input
              type="text"
              maxLength={500}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder="Nhập tin nhắn..."
              className="flex-1 rounded-xl border border-[#242D42] bg-[#121725] px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-[#F59E0B] focus:outline-none"
            />
            <button
              type="submit"
              disabled={sending || !draft.trim()}
              aria-label="Gửi"
              className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[#F59E0B] text-[#0B0F19] hover:bg-[#FBBF24] disabled:opacity-50"
            >
              <Send size={15} />
            </button>
          </form>
        </section>
      )}

      <button
        type="button"
        onClick={onToggle}
        aria-label={open ? 'Đóng hỗ trợ' : 'Hỗ trợ'}
        title="Hỗ trợ"
        className="fixed bottom-6 right-5 sm:right-6 z-40 flex h-14 w-14 items-center justify-center rounded-full bg-[#F59E0B] text-[#0B0F19] border-2 border-[#0B0F19] shadow-[0_14px_34px_rgba(0,0,0,0.55)] hover:bg-[#FBBF24] hover:scale-105 active:scale-95 transition-all"
      >
        {open ? <X size={22} /> : <Headphones size={24} />}
      </button>
    </>
  );
}

function ViewerAccountModal({
  user,
  onClose,
  onUserUpdated,
  onLoggedOut,
}: {
  user?: UserProfile;
  onClose: () => void;
  onUserUpdated?: (next: UserProfile) => void;
  onLoggedOut: () => void;
}) {
  const [email, setEmail] = useState(user?.email || '');
  const [bio, setBio] = useState(user?.bio || '');
  const [savingProfile, setSavingProfile] = useState(false);
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [sessions, setSessions] = useState<ViewerSessionItem[]>([]);

  useEffect(() => {
    apiFetch(`${API_BASE_URL}/api/auth/sessions`)
      .then(async (res) => {
        if (res.ok) setSessions(await res.json());
      })
      .catch(() => {});
  }, []);

  async function saveProfile(e: FormEvent) {
    e.preventDefault();
    setSavingProfile(true);
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/profile`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, bio, links: user?.links ?? [] }),
      });
      if (!res.ok) throw new Error();
      const updated = await res.json();
      onUserUpdated?.(updated);
      toast.success('Đã cập nhật thông tin tài khoản');
    } catch {
      toast.error('Không cập nhật được hồ sơ');
    } finally {
      setSavingProfile(false);
    }
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    if (newPassword !== confirmPassword) {
      toast.error('Mật khẩu xác nhận không khớp');
      return;
    }
    const res = await apiFetch(`${API_BASE_URL}/api/auth/change-password`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    const data = await res.json();
    if (res.ok) {
      toast.success('Đã đổi mật khẩu! Vui lòng đăng nhập lại.');
      onLoggedOut();
    } else {
      toast.error(data.detail || 'Đổi mật khẩu thất bại');
    }
  }

  async function logoutAll() {
    await apiFetch(`${API_BASE_URL}/api/auth/logout-all`, { method: 'POST' });
    toast.success('Đã thu hồi toàn bộ phiên đăng nhập');
    onLoggedOut();
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
    >
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl border border-slate-700 bg-[#121725] p-6 text-slate-100 shadow-2xl space-y-6">
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <h2 className="font-display text-lg font-bold text-white flex items-center gap-2">
            <FilmIcon size={18} className="text-amber-400" /> Tài khoản (@{user?.username || 'viewer'})
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
            aria-label="Đóng"
          >
            <X size={17} />
          </button>
        </div>

        <form onSubmit={(e) => void saveProfile(e)} className="space-y-3">
          <h3 className="text-xs font-bold uppercase tracking-wider text-amber-400">Thông tin cá nhân</h3>
          <label className="block text-xs text-slate-300 space-y-1">
            <span>Email liên hệ</span>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-[#0b0f19] px-3 py-2 text-sm text-white"
            />
          </label>
          <label className="block text-xs text-slate-300 space-y-1">
            <span>Giới thiệu</span>
            <input
              type="text"
              maxLength={160}
              value={bio}
              onChange={(e) => setBio(e.target.value)}
              placeholder="Gu phim của bạn..."
              className="w-full rounded-xl border border-slate-700 bg-[#0b0f19] px-3 py-2 text-sm text-white"
            />
          </label>
          <button
            type="submit"
            disabled={savingProfile}
            className="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-4 py-2 text-xs font-bold text-slate-950 hover:bg-amber-400"
          >
            <CheckCircle2 size={14} /> {savingProfile ? 'Đang lưu...' : 'Lưu thông tin'}
          </button>
        </form>

        <form onSubmit={(e) => void changePassword(e)} className="space-y-3 border-t border-slate-800 pt-4">
          <h3 className="text-xs font-bold uppercase tracking-wider text-amber-400 flex items-center gap-1.5">
            <KeyRound size={13} /> Đổi mật khẩu
          </h3>
          <input
            type="password"
            required
            placeholder="Mật khẩu hiện tại"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            className="w-full rounded-xl border border-slate-700 bg-[#0b0f19] px-3 py-2 text-sm text-white"
          />
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <input
              type="password"
              required
              minLength={8}
              placeholder="Mật khẩu mới (>= 8 ký tự)"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-[#0b0f19] px-3 py-2 text-sm text-white"
            />
            <input
              type="password"
              required
              minLength={8}
              placeholder="Nhập lại mật khẩu mới"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className="w-full rounded-xl border border-slate-700 bg-[#0b0f19] px-3 py-2 text-sm text-white"
            />
          </div>
          <button
            type="submit"
            className="rounded-xl border border-slate-600 bg-slate-800 px-4 py-2 text-xs font-bold text-white hover:border-amber-400"
          >
            Cập nhật mật khẩu
          </button>
        </form>

        <div className="space-y-2.5 border-t border-slate-800 pt-4 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-bold uppercase tracking-wider text-slate-400">
              Phiên đang đăng nhập ({sessions.length})
            </span>
            <button
              type="button"
              onClick={() => void logoutAll()}
              className="text-rose-400 font-semibold hover:underline"
            >
              Đăng xuất tất cả thiết bị
            </button>
          </div>
          {sessions.slice(0, 3).map((s) => (
            <div key={s.session_id} className="rounded-lg border border-slate-800 bg-[#0b0f19] px-3 py-2 text-slate-300">
              <div className="truncate">{s.user_agent || 'Trình duyệt web'}</div>
              <div className="text-[11px] text-slate-500 mt-0.5">Hết hạn: {s.expires_at}</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
