import { useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent } from 'react';
import { ArrowLeft, ArrowRight, Clapperboard, Clock, LogOut, MessageCircle, Play, Search, Sparkles } from 'lucide-react';
import './cinema.css';
import { API_BASE_URL } from '../types';
import { apiFetch } from '../lib/api';
import { emptyFilmPreferences, filmGenres, recommendFilms, searchable } from '../lib/filmRecommendations';
import type { Film, FilmPreferences } from '../lib/filmRecommendations';

type Turn = { id: string; film: string; text: string; author?: string; author_id?: number; reply?: string; failed?: boolean; parent_id?: string };

const artworks = ['peaks', 'city', 'forest', 'coast', 'lake', 'sky'];
function artwork(film: Film) {
  const seed = Array.from(film.film_id).reduce((value, char) => (31 * value + char.charCodeAt(0)) >>> 0, 0);
  return '/cinema/' + artworks[seed % artworks.length] + '.webp';
}
function filmInLocation() {
  return new URLSearchParams(window.location.search).get('film');
}

export default function FilmPage({ onLogout, canManage, viewerId }: {onLogout: () => void; canManage: boolean; viewerId: number}) {
  const [films, setFilms] = useState<Film[]>([]);
  const [status, setStatus] = useState('Đang tải danh mục phim…');
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(6);
  const [genre, setGenre] = useState('');
  const [selected, select] = useState(filmInLocation);
  const heading = useRef<HTMLHeadingElement>(null);
  const focusHeading = useRef(false);
  const film = films.find(item => item.film_id === selected);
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
      .then(async res => {
        if (!res.ok) throw new Error();
        const rows: Film[] = await res.json();
        setFilms(rows);
        setStatus(rows.length ? '' : 'Danh mục chưa có phim.');
      }).catch(() => { if (!controller.signal.aborted) setStatus('Không tải được danh mục. Hãy tải lại trang.'); });
    return () => controller.abort();
  }, []);
  const genres = Array.from(new Set(films.flatMap(filmGenres))).sort((a, b) => a.localeCompare(b, 'vi'));
  const searchTerm = searchable(query);
  const matches = films.filter(item => searchable(item.title).includes(searchTerm) && (!genre || filmGenres(item).includes(genre)));
  function navigate(event: MouseEvent<HTMLAnchorElement>, nextFilm: string | null) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    if (nextFilm !== selected) {
      window.history.pushState(window.history.state, '', event.currentTarget.href);
      focusHeading.current = true;
      select(nextFilm);
    }
    window.scrollTo(0, 0);
  }
  return <main className="cinema" id="cinema-home">
    <header className="cinema-header">
      <a className="cinema-brand" href="/phim" onClick={event => navigate(event, null)}><Clapperboard aria-hidden="true"/> Synapse<span>Cinema</span></a>
      <a className="cinema-library-link" href="/phim" onClick={event => navigate(event, null)}>Kho phim</a>
      <div className="cinema-account">{canManage && <a href="/">Dashboard</a>}
        <button type="button" onClick={onLogout}><LogOut size={16}/>Đăng xuất</button>
      </div>
    </header>
    {selected !== null ? <>
      <div className="cinema-detail-nav">
        <a href="/phim" onClick={event => navigate(event, null)}><ArrowLeft size={16} aria-hidden="true"/> Về kho phim</a>
      </div>
      {film
        ? <FilmDetail key={film.film_id} film={film} heading={heading} viewerId={viewerId}/>
        : <section className="cinema-section">
            <h1 ref={heading} tabIndex={-1}>Chi tiết phim</h1>
            <p role="status">{status || 'Không tìm thấy phim này.'}</p>
          </section>}
    </> : <section id="catalog" className="cinema-section">
      <h1 ref={heading} tabIndex={-1}>Kho phim</h1>
      {films.length > 0 && <FilmRecommendations key={viewerId} films={films} genres={genres} viewerId={viewerId} navigate={navigate}/>}
      <div className="cinema-tools"><h2>Tất cả phim</h2>
        <div className="cinema-filters"><label><Search size={16}/><input aria-label="Tìm phim" placeholder="Tìm theo tên phim…" value={query} onChange={e => {setQuery(e.target.value); setLimit(6);}}/></label>
        <select aria-label="Lọc theo thể loại" value={genre} onChange={e => {setGenre(e.target.value); setLimit(6);}}><option value="">Tất cả thể loại</option>{genres.map(g => <option key={g}>{g}</option>)}</select></div>
      </div>
      <div className="cinema-grid">{matches.slice(0,limit).map(item => <FilmCard key={item.film_id} film={item} navigate={navigate}/>)}</div>
      {(status || !matches.length) && <p role="status">{status || 'Không tìm thấy phim phù hợp.'}</p>}
      {matches.length > limit && <button className="cinema-more" onClick={() => setLimit(n => n + 12)}>Xem thêm phim <ArrowRight size={15}/></button>}
    </section>}
  </main>;
}

type FilmNavigation = (event: MouseEvent<HTMLAnchorElement>, nextFilm: string) => void;

function FilmCard({ film, navigate, reason }: { film: Film; navigate: FilmNavigation; reason?: string }) {
  return <a href={`/phim?film=${encodeURIComponent(film.film_id)}`} onClick={event => navigate(event, film.film_id)}>
    <span className="cinema-still"><img loading="lazy" src={artwork(film)} alt=""/><span>{film.title}</span></span>
    <span className="cinema-card-meta">{film.genre}{film.runtime_minutes > 0 && ' · ' + film.runtime_minutes + ' phút'}</span>
    {reason && <span className="cinema-match">{reason}</span>}
  </a>;
}

function FilmRecommendations({ films, genres, viewerId, navigate }: {
  films: Film[]; genres: string[]; viewerId: number; navigate: FilmNavigation;
}) {
  const storageKey = `synapse-film-preferences:${viewerId}`;
  const [preferences, setPreferences] = useState<FilmPreferences>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey) || 'null');
      if (typeof saved?.description === 'string' && typeof saved.genre === 'string'
        && Number.isInteger(saved.maxMinutes) && saved.maxMinutes >= 0 && saved.maxMinutes <= 999) return saved;
    } catch { /* The form also works without browser storage. */ }
    return emptyFilmPreferences;
  });
  const [draft, setDraft] = useState(preferences);
  const hasPreferences = Boolean(preferences.description || preferences.genre || preferences.maxMinutes);
  const matches = useMemo(() => hasPreferences ? recommendFilms(films, preferences) : [], [films, hasPreferences, preferences]);

  function apply(next: FilmPreferences) {
    setPreferences(next);
    try {
      if (next.description || next.genre || next.maxMinutes) localStorage.setItem(storageKey, JSON.stringify(next));
      else localStorage.removeItem(storageKey);
    } catch { /* Keep the selected preferences in memory. */ }
  }

  return <section className="cinema-recommendations" aria-labelledby="film-recommendation-heading">
    <h2 id="film-recommendation-heading"><Sparkles size={22} aria-hidden="true"/> Gợi ý cho bạn</h2>
    <form onSubmit={event => {
      event.preventDefault();
      apply({ ...draft, description: draft.description.trim() });
    }}>
      <label className="cinema-preference-text">Bạn muốn xem gì?
        <input value={draft.description} maxLength={240} placeholder="Ví dụ: Phim bí ẩn dưới 90 phút"
          onChange={event => setDraft({ ...draft, description: event.target.value })}/>
      </label>
      <label>Thể loại
        <select aria-label="Thể loại" value={draft.genre} onChange={event => setDraft({ ...draft, genre: event.target.value })}>
          <option value="">Bất kỳ</option>
          {genres.map(genre => <option key={genre}>{genre}</option>)}
        </select>
      </label>
      <label>Thời lượng tối đa
        <select aria-label="Thời lượng tối đa" value={draft.maxMinutes} onChange={event => setDraft({ ...draft, maxMinutes: Number(event.target.value) })}>
          <option value={0}>Bất kỳ</option>
          {[60, 90, 120, 150].map(minutes => <option key={minutes} value={minutes}>{minutes} phút</option>)}
        </select>
      </label>
      <button type="submit" className="cinema-primary" disabled={!draft.description.trim() && !draft.genre && !draft.maxMinutes}>Gợi ý phim</button>
      {hasPreferences && <button type="button" className="cinema-reset" onClick={() => {
        setDraft(emptyFilmPreferences);
        apply(emptyFilmPreferences);
      }}>Xóa gu xem</button>}
    </form>
    <div aria-live="polite">
      {hasPreferences && (matches.length > 0
        ? <div className="cinema-grid">{matches.map(({ film, reasons }) => <FilmCard key={film.film_id} film={film} navigate={navigate} reason={reasons.join(' · ')}/>)}</div>
        : <p className="cinema-empty">Chưa tìm được phim phù hợp. Thử nhập một chủ đề ngắn hơn hoặc nới bộ lọc.</p>)}
    </div>
  </section>;
}

function FilmDetail({ film, heading, viewerId }: { film: Film; heading: React.RefObject<HTMLHeadingElement | null>; viewerId: number }) {
  const player = useRef<HTMLVideoElement>(null);
  const [videoError, setVideoError] = useState(false);
  const [mode, setMode] = useState<'comments' | 'support'>('comments');

  return <>
    <section className="cinema-hero" aria-labelledby="film-title">
      <img src={artwork(film)} alt="" className="cinema-backdrop"/>
      <div className="cinema-feature">
        <div className="cinema-meta">{film.genre}{film.runtime_minutes > 0 && <span><Clock size={14} aria-hidden="true"/>{film.runtime_minutes} phút</span>}</div>
        <h1 id="film-title" ref={heading} tabIndex={-1}>{film.title}</h1>
        <p>{film.synopsis}</p>
        <div className="cinema-actions">
          {film.video_url && <a className="cinema-primary" href="#player" onClick={() => void player.current?.play().catch(() => {})}><Play size={17} aria-hidden="true"/> Xem phim</a>}
          <a className={film.video_url ? undefined : 'cinema-primary'} href="#discussion" onClick={() => setMode('comments')}><MessageCircle size={17} aria-hidden="true"/> Xem bình luận</a>
        </div>
      </div>
    </section>
    {film.video_url && <section className="cinema-section cinema-detail" aria-label="Trình phát phim">
      <video ref={player} id="player" controls playsInline preload="metadata" aria-label={film.title} src={film.video_url} onError={() => setVideoError(true)} onLoadedMetadata={() => setVideoError(false)}/>
      {film.video_url && videoError && <p role="status" className="cinema-video-error">Chưa phát được video. <button onClick={() => player.current?.load()}>Tải lại video</button></p>}
    </section>}
    <section className="cinema-section cinema-detail" id="discussion" aria-labelledby="discussion-title">
      <h2 id="discussion-title">Thảo luận về phim</h2>
      {!film.video_url && <p className="cinema-availability">Phim này chưa có video.</p>}
      <nav aria-label="Trao đổi về phim" className="cinema-tabs">
        <button aria-pressed={mode === 'comments'} onClick={() => setMode('comments')}>Bình luận cộng đồng</button>
        <button aria-pressed={mode === 'support'} onClick={() => setMode('support')}>Chat riêng với hỗ trợ</button>
      </nav>
      <FilmDiscussion key={film.film_id + mode} selected={film.film_id} mode={mode} viewerId={viewerId}/>
    </section>
  </>;
}

function FilmDiscussion({ selected, mode, viewerId }: { selected: string; mode: 'comments' | 'support'; viewerId: number }) {
  const [parent, setParent] = useState<Turn | null>(null);
  const [reportTarget, setReportTarget] = useState('');
  const [editingId, setEditingId] = useState('');
  const [editingText, setEditingText] = useState('');
  const [notice, setNotice] = useState('');
  const composer = useRef<HTMLTextAreaElement>(null);
  async function saveEdit(id: string) {
    const cleaned = editingText.trim();
    if (!cleaned) return;
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments/${encodeURIComponent(id)}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: cleaned }),
      });
      if (!response.ok) throw new Error();
      writeVersion.current += 1;
      setHistory(prev => ({
        ...prev,
        [selected]: (prev[selected] ?? []).map(item => item.id === id ? { ...item, text: cleaned } : item),
      }));
      setEditingId('');
      setEditingText('');
      setNotice('Đã cập nhật bình luận.');
    } catch { setNotice('Chưa sửa được bình luận. Bạn có thể thử lại.'); }
  }
  async function report(id: string, reason: string) {
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/comments/${encodeURIComponent(id)}/report`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason }),
      });
      if (!response.ok) throw new Error();
      setReportTarget('');
      setNotice('Đã nhận báo cáo của bạn.');
    } catch { setNotice('Chưa gửi được báo cáo. Bạn có thể thử lại.'); }
  }
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [history, setHistory] = useState<Record<string, Turn[]>>({});
  const [historyError, setHistoryError] = useState('');
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const writeVersion = useRef(0);
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    setHistoryError('');
    let fetching = false;
    const refresh = async () => {
      if (fetching) return;
      fetching = true;
      const version = writeVersion.current;
      await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(selected)}/${mode}`, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error();
        const rows: Omit<Turn, 'film'>[] = await response.json();
        if (!controller.signal.aborted && writeVersion.current === version) {
          setHistoryError('');
          setHistory(previous => ({ ...previous, [selected]: rows.map(row => ({ ...row, film: selected })) }));
        }
      })
      .catch(() => { if (!controller.signal.aborted) setHistoryError('Chưa tải được lịch sử trao đổi.'); })
      .finally(() => { fetching = false; });
    };
    void refresh();
    const interval = mode === "comments" ? window.setInterval(() => { if (!document.hidden) void refresh(); }, 3000) : undefined;
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [selected, mode]);
  async function send(turn: Turn) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setTurns(prev => [...prev.filter(item => item.id !== turn.id), turn]);
    setDraft('');
    try {
      const response = await apiFetch(`${API_BASE_URL}/api/films/${encodeURIComponent(turn.film)}/${mode}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: turn.id, text: turn.text, parent_id: turn.parent_id }),
      });
      if (!response.ok) throw new Error();
      const data = await response.json();
      writeVersion.current += 1;
      const saved = { ...turn, id: data.id, author: data.author, author_id: viewerId, reply: data.reply_text };
      setHistory(prev => ({ ...prev, [turn.film]: [...(prev[turn.film] ?? []).filter(item => item.id !== saved.id), saved] }));
      setTurns(prev => prev.filter(item => item.id !== turn.id));
    } catch {
      setTurns(prev => prev.map(item => item.id === turn.id ? { ...item, failed: true } : item));
    } finally { lock.current = false; setBusy(false); }
  }

  return <div className="cinema-thread">
          <h3 className="sr-only">{mode === 'comments' ? 'Bình luận cộng đồng' : 'Chat riêng với hỗ trợ'}</h3>
          {historyError && <p role="status">{historyError}</p>}
          {notice && <p role="status">{notice}</p>}
          {!historyError && history[selected]?.length === 0 && !turns.length && <p className="cinema-empty">{mode === 'comments' ? 'Chưa có bình luận. Bạn nghĩ gì về phim này?' : 'Bạn muốn hỏi gì về phim này?'}</p>}
          <div aria-live="polite">{[...(history[selected] ?? []), ...turns.filter(t => t.film === selected)].map(t => <article key={t.id} className="mb-4 border-l-2 border-teal-600 pl-3">
            {t.parent_id && <blockquote className="truncate rounded bg-stone-100 px-2 text-sm">Trả lời · {history[selected]?.find(item => item.id === t.parent_id)?.text ?? 'Bình luận trước'}</blockquote>}
            {t.author && <strong>{t.author}</strong>}<p className="break-words">{t.text}</p>
            {t.reply && <p className="cinema-answer"><strong>Synapse AI</strong>{t.reply}</p>}
            {(t.failed || turns.includes(t)) && <p className="mt-1 text-sm text-stone-600">{t.failed ? 'Gửi chưa thành công.' : 'Đang gửi…'}</p>}
            {mode === 'comments' && t.author && <div className="flex flex-wrap gap-4 text-sm">
              <button onClick={() => { setParent(t); composer.current?.focus(); }}>Trả lời</button>
              {t.author_id === viewerId && (
                <button onClick={() => { setEditingId(t.id); setEditingText(t.text); setNotice(''); }}>Sửa</button>
              )}
              <button onClick={() => { setReportTarget(t.id); setNotice(''); }}>Báo cáo</button>
              {reportTarget === t.id && <select aria-label="Lý do báo cáo" value="" onChange={e => void report(t.id, e.target.value)}>
                <option disabled value="">Chọn lý do</option><option value="spoiler">Tiết lộ nội dung</option><option value="spam">Spam</option><option value="abuse">Quấy rối</option><option value="other">Khác</option>
              </select>}
            </div>}
            {mode === 'comments' && editingId === t.id && (
              <div className="mt-2 flex flex-wrap gap-2">
                <input aria-label="Nội dung chỉnh sửa" className="flex-1 rounded border px-2 py-1 text-sm" maxLength={500} value={editingText} onChange={e => setEditingText(e.target.value)} />
                <button type="button" className="rounded bg-teal-800 px-3 py-1 text-xs text-white" onClick={() => void saveEdit(t.id)}>Lưu sửa</button>
                <button type="button" className="text-xs underline" onClick={() => setEditingId('')}>Hủy</button>
              </div>
            )}
            {t.failed && <button disabled={busy} className="underline" onClick={() => send({...t, failed:false})}>Thử lại</button>}
          </article>)}</div>
          <form onSubmit={e => { e.preventDefault(); if (draft.trim() && !busy) { void send({id:crypto.randomUUID(), film:selected, text:draft.trim(), parent_id:parent?.id}); setParent(null); } }}>
            {parent && <p>Đang trả lời {parent.author} <button type="button" className="underline" onClick={() => setParent(null)}>Hủy</button></p>}
            <textarea ref={composer} aria-label="Bình luận về phim" className="w-full rounded border p-3" placeholder={mode === 'comments' ? 'Viết bình luận công khai…' : 'Nhập câu hỏi riêng…'} maxLength={500} value={draft} onChange={e => setDraft(e.target.value)} />
            <button disabled={busy || !draft.trim()} className="mt-2 rounded bg-teal-800 px-4 py-2 text-white disabled:opacity-50">{mode === 'comments' ? 'Đăng bình luận' : 'Gửi câu hỏi'}</button>
          </form>
        </div>;
}
