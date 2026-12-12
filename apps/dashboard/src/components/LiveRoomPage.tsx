import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  Clapperboard,
  Clock3,
  Eye,
  EyeOff,
  LogOut,
  Pin,
  PinOff,
  Plus,
  Radio,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  Users,
  Wifi,
  WifiOff,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { API_BASE_URL, type UserProfile } from '../types';
import { apiFetch } from '../lib/api';

interface RoomInfo {
  room_id: string;
  film_id: string;
  film_title?: string;
  genre?: string;
  runtime_minutes?: string | number;
  synopsis?: string;
  title: string;
  status: 'live' | 'ended';
  slow_mode_seconds: number;
  spoiler_filter_enabled: boolean;
  pinned_seq: number | null;
  pinned_message: RoomMessage | null;
  video_url: string | null;
  viewer_count: number;
}

interface RoomMessage {
  seq: number;
  room_id: string;
  request_id: string;
  user_id: number;
  username: string;
  role: string;
  text: string;
  is_spoiler: boolean;
  moderation_status: 'visible' | 'hidden_spoiler' | 'pending_review' | 'removed';
  moderation_reason?: string;
  created_at: string;
}

function resolveRoomWsUrl(roomId: string): string {
  const base = API_BASE_URL
    ? API_BASE_URL.replace(/^http/, 'ws')
    : `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}`;
  return `${base}/ws/rooms/${encodeURIComponent(roomId)}`;
}

function getRoomParam(): string | null {
  return new URLSearchParams(window.location.search).get('room');
}

function getFilmParam(): string | null {
  return new URLSearchParams(window.location.search).get('film');
}

export default function LiveRoomPage({
  token,
  user,
  canManage,
  onBackToCatalog,
  onGoDashboard,
  onLogout,
}: {
  token: string;
  user: UserProfile;
  canManage: boolean;
  onBackToCatalog: () => void;
  onGoDashboard?: () => void;
  onLogout: () => void;
}) {
  const [rooms, setRooms] = useState<RoomInfo[]>([]);
  const [activeRoomId, setActiveRoomId] = useState<string | null>(getRoomParam);
  const [room, setRoom] = useState<RoomInfo | null>(null);
  const [messages, setMessages] = useState<RoomMessage[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [draft, setDraft] = useState('');
  const [draftSpoiler, setDraftSpoiler] = useState(false);
  const [sending, setSending] = useState(false);
  const [cooldownLeft, setCooldownLeft] = useState(0);
  const [revealedSeqs, setRevealedSeqs] = useState<Record<number, boolean>>({});
  const [createOpen, setCreateOpen] = useState(false);
  const [newFilmId, setNewFilmId] = useState(getFilmParam() || 'FILM002');
  const [newTitle, setNewTitle] = useState('');
  const [newSlowSec, setNewSlowSec] = useState(0);

  const latestSeqRef = useRef<number>(0);
  const chatEndRef = useRef<HTMLDivElement>(null);

  const mergeMessages = useCallback((incoming: RoomMessage[]) => {
    if (!incoming.length) return;
    setMessages((prev) => {
      const bySeq = new Map<number, RoomMessage>();
      for (const m of prev) bySeq.set(m.seq, m);
      for (const m of incoming) {
        if (m.moderation_status === 'removed') bySeq.delete(m.seq);
        else bySeq.set(m.seq, m);
      }
      const next = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
      if (next.length) {
        latestSeqRef.current = Math.max(latestSeqRef.current, next[next.length - 1].seq);
      }
      return next;
    });
  }, []);

  useEffect(() => {
    let disposed = false;
    apiFetch(`${API_BASE_URL}/api/rooms`)
      .then(async (res) => {
        if (!res.ok || disposed) return;
        const list: RoomInfo[] = await res.json();
        if (disposed) return;
        setRooms(list);
        setActiveRoomId((prev) => {
          if (prev && list.some((r) => r.room_id === prev)) return prev;
          const targetFilm = getFilmParam();
          if (targetFilm) {
            const match = list.find((r) => r.film_id.toUpperCase() === targetFilm.toUpperCase());
            if (match) return match.room_id;
          }
          return list[0]?.room_id ?? null;
        });
      })
      .catch(() => {})
      .finally(() => {
        if (!disposed) setLoading(false);
      });
    return () => {
      disposed = true;
    };
  }, []);

  useEffect(() => {
    if (cooldownLeft <= 0) return;
    const t = window.setTimeout(() => setCooldownLeft((v) => Math.max(0, v - 1)), 1000);
    return () => window.clearTimeout(t);
  }, [cooldownLeft]);

  // Load selected room snapshot then subscribe via WebSocket with after_seq reconnect catch-up
  useEffect(() => {
    if (!activeRoomId) return;
    let disposed = false;
    let socket: WebSocket | null = null;
    let reconnectTimer: number | undefined;
    latestSeqRef.current = 0;

    const initAndConnect = async () => {
      try {
        const res = await apiFetch(`${API_BASE_URL}/api/rooms/${encodeURIComponent(activeRoomId)}`);
        if (!res.ok || disposed) return;
        const data = await res.json();
        setRoom(data.room);
        setMessages(data.messages || []);
        latestSeqRef.current = Number(data.latest_seq || 0);
      } catch {
        // Keep retrying via WS
      }

      const connectWs = () => {
        if (disposed) return;
        const ws = new WebSocket(resolveRoomWsUrl(activeRoomId));
        socket = ws;

        ws.onopen = () => {
          if (disposed || socket !== ws) return;
          ws.send(JSON.stringify({ token, after_seq: latestSeqRef.current }));
          setWsConnected(true);
        };

        ws.onmessage = (event) => {
          if (disposed || socket !== ws) return;
          try {
            const frame = JSON.parse(event.data);
            if (frame.type === 'room_catchup') {
              if (frame.data?.room) setRoom(frame.data.room);
              const missed: RoomMessage[] = frame.data?.messages || [];
              if (missed.length > 0 && latestSeqRef.current > 0) {
                toast.info(`Đã tự đồng bộ ${missed.length} tin nhắn sau khi nối lại`);
              }
              mergeMessages(missed);
            } else if (frame.type === 'room_message' && frame.data) {
              mergeMessages([frame.data]);
            } else if (frame.type === 'room_moderated' && frame.data) {
              mergeMessages([frame.data]);
            } else if (frame.type === 'room_state' && frame.data) {
              setRoom(frame.data);
              setRooms((prev) =>
                prev.map((r) => (r.room_id === frame.data.room_id ? frame.data : r)),
              );
            }
          } catch {
            // Ignore malformed socket frames
          }
        };

        ws.onclose = (event) => {
          if (socket !== ws) return;
          socket = null;
          if (!disposed) {
            setWsConnected(false);
            if (event.code !== 1008) {
              reconnectTimer = window.setTimeout(connectWs, 1800);
            }
          }
        };
      };

      connectWs();
    };

    void initAndConnect();

    return () => {
      disposed = true;
      setWsConnected(false);
      if (reconnectTimer !== undefined) window.clearTimeout(reconnectTimer);
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onclose = null;
        socket.close();
      }
    };
  }, [activeRoomId, mergeMessages, token]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length]);

  async function sendChat(e: FormEvent) {
    e.preventDefault();
    if (!activeRoomId || !draft.trim() || sending || cooldownLeft > 0) return;
    const text = draft.trim();
    const requestId = crypto.randomUUID();
    setSending(true);
    try {
      const res = await apiFetch(
        `${API_BASE_URL}/api/rooms/${encodeURIComponent(activeRoomId)}/messages`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, request_id: requestId, is_spoiler: draftSpoiler }),
        },
      );
      const data = await res.json();
      if (!res.ok) {
        if (res.status === 429 && room?.slow_mode_seconds) {
          setCooldownLeft(room.slow_mode_seconds);
        }
        toast.error(data.detail || 'Không gửi được tin nhắn');
        return;
      }
      setDraft('');
      setDraftSpoiler(false);
      if (data.message) mergeMessages([data.message]);
      if (room?.slow_mode_seconds && !canManage) {
        setCooldownLeft(room.slow_mode_seconds);
      }
    } catch {
      toast.error('Mất kết nối — thử gửi lại');
    } finally {
      setSending(false);
    }
  }

  async function updateSettings(patch: {
    slow_mode_seconds?: number;
    spoiler_filter_enabled?: boolean;
    clear_pin?: boolean;
  }) {
    if (!activeRoomId) return;
    const res = await apiFetch(
      `${API_BASE_URL}/api/rooms/${encodeURIComponent(activeRoomId)}/settings`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      },
    );
    if (res.ok) {
      const updated: RoomInfo = await res.json();
      setRoom(updated);
      toast.success('Đã cập nhật thiết lập phòng');
    }
  }

  async function moderateMsg(seq: number, action: 'mark_spoiler' | 'restore' | 'remove' | 'pin') {
    if (!activeRoomId) return;
    const res = await apiFetch(
      `${API_BASE_URL}/api/rooms/${encodeURIComponent(activeRoomId)}/messages/${seq}/moderate`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      },
    );
    if (res.ok) {
      const data = await res.json();
      if (data.message) mergeMessages([data.message]);
      if (data.room) setRoom(data.room);
      toast.success(
        action === 'pin'
          ? 'Đã ghim tin nhắn lên đầu phòng'
          : action === 'remove'
            ? 'Đã xóa tin nhắn'
            : 'Đã cập nhật trạng thái tin nhắn',
      );
    }
  }

  async function createRoom(e: FormEvent) {
    e.preventDefault();
    if (!newFilmId.trim() || !newTitle.trim()) return;
    const res = await apiFetch(`${API_BASE_URL}/api/rooms`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        film_id: newFilmId.trim().toUpperCase(),
        title: newTitle.trim(),
        slow_mode_seconds: newSlowSec,
        spoiler_filter_enabled: true,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      toast.error(data.detail || 'Không tạo được phòng chiếu');
      return;
    }
    setRooms((prev) => [data, ...prev]);
    setActiveRoomId(data.room_id);
    setCreateOpen(false);
    setNewTitle('');
    toast.success('Đã mở phòng chiếu mới!');
  }

  return (
    <div className="min-h-screen bg-[#0B0F19] text-slate-100 font-sans">
      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-[#242D42] bg-[#0B0F19]/95 px-5 sm:px-8 py-3.5 flex flex-wrap items-center justify-between gap-4 backdrop-blur-md">
        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={onBackToCatalog}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#242D42] bg-[#121725] px-3 py-1.5 text-xs font-semibold text-slate-200 hover:border-[#F59E0B] hover:text-[#F59E0B]"
          >
            <ArrowLeft size={14} /> Kho phim
          </button>
          <div className="flex items-center gap-2 font-display text-lg font-extrabold text-white">
            <Clapperboard size={18} className="text-[#F59E0B]" />
            <span>Phòng Chiếu Live</span>
          </div>
        </div>

        <div className="flex items-center gap-2.5 text-xs">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 font-semibold ${
              wsConnected
                ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                : 'border-amber-500/40 bg-amber-500/10 text-amber-300'
            }`}
          >
            {wsConnected ? <Wifi size={12} /> : <WifiOff size={12} />}
            {wsConnected ? 'Trực tuyến' : 'Đang nối lại…'}
          </span>

          {canManage && (
            <button
              type="button"
              onClick={() => setCreateOpen(true)}
              className="inline-flex items-center gap-1 rounded-xl bg-[#D97706] px-3 py-1.5 font-bold text-white hover:bg-[#B45309]"
            >
              <Plus size={14} /> Mở phòng mới
            </button>
          )}
          {canManage && onGoDashboard && (
            <button
              type="button"
              onClick={onGoDashboard}
              className="rounded-xl border border-[#242D42] bg-[#121725] px-3 py-1.5 font-semibold text-slate-200 hover:border-[#F59E0B]"
            >
              Dashboard
            </button>
          )}
          <button
            type="button"
            onClick={onLogout}
            className="inline-flex items-center gap-1 rounded-xl border border-[#242D42] bg-[#121725] px-3 py-1.5 font-semibold text-slate-300 hover:border-rose-400 hover:text-rose-300"
          >
            <LogOut size={13} /> Đăng xuất
          </button>
        </div>
      </header>

      <div className="mx-auto max-w-7xl px-4 sm:px-8 py-6 space-y-6">
        {/* Room Selector */}
        <div className="flex flex-wrap items-center gap-2.5">
          {rooms.map((r) => {
            const active = r.room_id === activeRoomId;
            return (
              <button
                key={r.room_id}
                type="button"
                onClick={() => setActiveRoomId(r.room_id)}
                className={`inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-colors ${
                  active
                    ? 'border-[#F59E0B] bg-[#171E2F] text-[#FDE68A]'
                    : 'border-[#242D42] bg-[#121725] text-slate-300 hover:border-slate-500'
                }`}
              >
                <Radio size={13} className={r.status === 'live' ? 'text-rose-400' : 'text-slate-500'} />
                <span>{r.title}</span>
              </button>
            );
          })}
        </div>

        {loading || !room ? (
          <div className="rounded-2xl border border-[#242D42] bg-[#121725] p-12 text-center text-sm text-slate-400">
            {loading ? 'Đang kết nối phòng chiếu…' : 'Chưa có phòng chiếu nào đang hoạt động.'}
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            {/* Video Stage */}
            <div className="lg:col-span-8 space-y-4">
              <div className="overflow-hidden rounded-2xl border border-[#242D42] bg-black">
                {room.video_url ? (
                  <video
                    key={room.room_id}
                    src={room.video_url}
                    controls
                    playsInline
                    preload="metadata"
                    className="w-full max-h-[60vh] bg-black"
                  />
                ) : (
                  <div className="aspect-video flex flex-col items-center justify-center bg-[#121725] text-slate-400 p-8 text-center space-y-2">
                    <Sparkles size={26} className="text-[#F59E0B]" />
                    <p className="text-sm font-semibold text-white">
                      {room.film_title || room.film_id} · Phòng trò chuyện trực tiếp
                    </p>
                    <p className="text-xs text-slate-400">
                      Phim này chưa gắn video URL, khán giả vẫn có thể giao lưu trực tiếp trong khung chat bên cạnh.
                    </p>
                  </div>
                )}
              </div>

              <div className="rounded-2xl border border-[#242D42] bg-[#121725] p-5 flex flex-wrap items-start justify-between gap-4">
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="rounded-md bg-rose-600 px-2 py-0.5 font-bold uppercase text-white">
                      Live
                    </span>
                    <span className="font-semibold text-[#F59E0B]">
                      {room.film_title || room.film_id}
                    </span>
                    {room.genre && <span className="text-slate-400">· {room.genre}</span>}
                  </div>
                  <h1 className="font-display text-2xl font-extrabold text-white">{room.title}</h1>
                  {room.synopsis && <p className="text-sm text-slate-300 max-w-2xl">{room.synopsis}</p>}
                </div>

                <div className="flex items-center gap-3 text-xs">
                  <span className="inline-flex items-center gap-1.5 rounded-xl border border-[#242D42] bg-[#0B0F19] px-3 py-2 font-semibold text-slate-200">
                    <Users size={14} className="text-[#F59E0B]" /> {room.viewer_count} đang xem
                  </span>
                </div>
              </div>
            </div>

            {/* Live Chat Column */}
            <div className="lg:col-span-4 rounded-2xl border border-[#242D42] bg-[#121725] flex flex-col h-[640px] overflow-hidden">
              <div className="border-b border-[#242D42] px-4 py-3 flex items-center justify-between gap-2">
                <div>
                  <h2 className="font-display text-sm font-bold text-white">Chat phòng chiếu</h2>
                  <p className="text-[11px] text-slate-400">
                    {room.slow_mode_seconds > 0
                      ? `Gửi chậm: ${room.slow_mode_seconds}s/tin`
                      : 'Tự do trao đổi'}
                    {room.spoiler_filter_enabled ? ' · Tự che spoiler' : ''}
                  </p>
                </div>
                {canManage && (
                  <div className="flex items-center gap-1.5">
                    <select
                      aria-label="Chế độ gửi chậm"
                      value={room.slow_mode_seconds}
                      onChange={(e) => void updateSettings({ slow_mode_seconds: Number(e.target.value) })}
                      className="rounded-lg border border-[#242D42] bg-[#0B0F19] px-2 py-1 text-[11px] text-slate-200"
                    >
                      <option value={0}>Không trễ</option>
                      <option value={5}>Chậm 5s</option>
                      <option value={15}>Chậm 15s</option>
                    </select>
                    <button
                      type="button"
                      onClick={() =>
                        void updateSettings({ spoiler_filter_enabled: !room.spoiler_filter_enabled })
                      }
                      className={`rounded-lg border px-2 py-1 text-[11px] font-semibold ${
                        room.spoiler_filter_enabled
                          ? 'border-amber-500/40 bg-amber-500/15 text-amber-300'
                          : 'border-[#242D42] bg-[#0B0F19] text-slate-400'
                      }`}
                    >
                      <ShieldAlert size={12} className="inline mr-1" />
                      {room.spoiler_filter_enabled ? 'Lọc spoil ON' : 'Lọc spoil OFF'}
                    </button>
                  </div>
                )}
              </div>

              {/* Pinned Message Banner */}
              {room.pinned_message && (
                <div className="border-b border-amber-500/30 bg-[#171E2F] px-4 py-2.5 flex items-start justify-between gap-2 text-xs">
                  <div className="space-y-0.5 min-w-0">
                    <div className="flex items-center gap-1 font-bold text-[#F59E0B]">
                      <Pin size={12} /> Tin được ghim · @{room.pinned_message.username}
                    </div>
                    <p className="text-slate-200 break-words">{room.pinned_message.text}</p>
                  </div>
                  {canManage && (
                    <button
                      type="button"
                      onClick={() => void updateSettings({ clear_pin: true })}
                      className="text-slate-400 hover:text-white shrink-0"
                      title="Bỏ ghim"
                    >
                      <PinOff size={13} />
                    </button>
                  )}
                </div>
              )}

              {/* Message Feed */}
              <div className="flex-1 overflow-y-auto p-4 space-y-2.5 text-sm">
                {messages.length === 0 ? (
                  <p className="text-center text-xs text-slate-500 py-8">
                    Chưa có tin nhắn nào trong phòng. Hãy gửi lời chào đầu tiên!
                  </p>
                ) : (
                  messages.map((m) => {
                    const isHiddenSpoiler =
                      (m.moderation_status === 'hidden_spoiler' || m.is_spoiler) &&
                      !revealedSeqs[m.seq];

                    return (
                      <div
                        key={m.seq}
                        className="group rounded-xl border border-[#242D42]/80 bg-[#0B0F19] px-3 py-2 text-xs space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-amber-300">
                            @{m.username}
                            {m.role !== 'viewer' && (
                              <span className="ml-1.5 rounded bg-emerald-600/20 px-1.5 py-0.5 text-[10px] text-emerald-300">
                                Host
                              </span>
                            )}
                          </span>
                          <span className="font-mono text-[10px] text-slate-500">#{m.seq}</span>
                        </div>

                        {isHiddenSpoiler ? (
                          <div className="flex items-center justify-between gap-2 rounded-lg border border-dashed border-amber-500/40 bg-[#171E2F] px-2.5 py-1.5 text-[11px] text-amber-200">
                            <span className="inline-flex items-center gap-1">
                              <EyeOff size={12} /> Tin nghi vấn tiết lộ nội dung
                            </span>
                            <button
                              type="button"
                              onClick={() => setRevealedSeqs((p) => ({ ...p, [m.seq]: true }))}
                              className="inline-flex items-center gap-1 font-bold underline"
                            >
                              <Eye size={11} /> Xem
                            </button>
                          </div>
                        ) : (
                          <p className="text-slate-100 break-words leading-relaxed">{m.text}</p>
                        )}

                        {canManage && (
                          <div className="flex items-center gap-3 pt-1 text-[10px] text-slate-400">
                            <button
                              type="button"
                              onClick={() => void moderateMsg(m.seq, 'pin')}
                              className="hover:text-amber-300 inline-flex items-center gap-0.5"
                            >
                              <Pin size={10} /> Ghim
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                void moderateMsg(
                                  m.seq,
                                  m.moderation_status === 'hidden_spoiler' ? 'restore' : 'mark_spoiler',
                                )
                              }
                              className="hover:text-amber-300 inline-flex items-center gap-0.5"
                            >
                              <EyeOff size={10} />{' '}
                              {m.moderation_status === 'hidden_spoiler' ? 'Bỏ che' : 'Che spoil'}
                            </button>
                            <button
                              type="button"
                              onClick={() => void moderateMsg(m.seq, 'remove')}
                              className="hover:text-rose-400 inline-flex items-center gap-0.5"
                            >
                              <Trash2 size={10} /> Xóa
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
                <div ref={chatEndRef} />
              </div>

              {/* Composer */}
              <form
                onSubmit={(e) => void sendChat(e)}
                className="border-t border-[#242D42] bg-[#0B0F19] p-3 space-y-2"
              >
                <div className="flex gap-2">
                  <input
                    type="text"
                    maxLength={500}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    placeholder={
                      cooldownLeft > 0
                        ? `Đợi ${cooldownLeft}s (gửi chậm)...`
                        : `Nhắn với tư cách @${user.username}...`
                    }
                    className="flex-1 rounded-xl border border-[#242D42] bg-[#121725] px-3 py-2 text-xs text-white placeholder:text-slate-500 focus:border-[#F59E0B] focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={sending || !draft.trim() || cooldownLeft > 0}
                    className="inline-flex items-center justify-center rounded-xl bg-[#F59E0B] px-3.5 text-xs font-bold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
                    aria-label="Gửi tin nhắn phòng chiếu"
                  >
                    {cooldownLeft > 0 ? (
                      <span className="inline-flex items-center gap-1 font-mono">
                        <Clock3 size={13} /> {cooldownLeft}s
                      </span>
                    ) : (
                      <Send size={14} />
                    )}
                  </button>
                </div>
                <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-400 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={draftSpoiler}
                    onChange={(e) => setDraftSpoiler(e.target.checked)}
                    className="accent-amber-500"
                  />
                  Đánh dấu Spoiler
                </label>
              </form>
            </div>
          </div>
        )}
      </div>

      {/* Create Room Modal (Operator Only) */}
      {createOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
          role="dialog"
          aria-modal="true"
        >
          <form
            onSubmit={(e) => void createRoom(e)}
            className="w-full max-w-md rounded-2xl border border-[#242D42] bg-[#121725] p-6 space-y-4 text-sm"
          >
            <div className="flex items-center justify-between">
              <h3 className="font-display text-lg font-bold text-white">Tạo phòng chiếu mới</h3>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="text-slate-400 hover:text-white"
              >
                <X size={17} />
              </button>
            </div>
            <label className="block text-xs text-slate-300 space-y-1">
              <span>Mã phim (ví dụ FILM002)</span>
              <input
                type="text"
                required
                value={newFilmId}
                onChange={(e) => setNewFilmId(e.target.value)}
                className="w-full rounded-xl border border-[#242D42] bg-[#0B0F19] px-3 py-2 text-sm text-white"
              />
            </label>
            <label className="block text-xs text-slate-300 space-y-1">
              <span>Tên buổi chiếu</span>
              <input
                type="text"
                required
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                placeholder="Công chiếu tập cuối tối thứ 6"
                className="w-full rounded-xl border border-[#242D42] bg-[#0B0F19] px-3 py-2 text-sm text-white"
              />
            </label>
            <label className="block text-xs text-slate-300 space-y-1">
              <span>Chế độ gửi chậm (giây)</span>
              <input
                type="number"
                min={0}
                max={120}
                value={newSlowSec}
                onChange={(e) => setNewSlowSec(Number(e.target.value))}
                className="w-full rounded-xl border border-[#242D42] bg-[#0B0F19] px-3 py-2 text-sm text-white"
              />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                className="rounded-xl border border-[#242D42] px-4 py-2 text-xs text-slate-300"
              >
                Hủy
              </button>
              <button
                type="submit"
                className="rounded-xl bg-[#D97706] px-4 py-2 text-xs font-bold text-white"
              >
                Tạo phòng Live
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
