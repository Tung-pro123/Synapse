import { apiFetch } from '../lib/api';
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { BookOpen, CheckCheck, Clock, CornerDownRight, GitBranch, LoaderCircle, Plus, Search, Send, Users, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  formatAction,
  formatConversationLabel,
  formatIsoVnTimestamp,
  formatPlatformName,
  formatViewerName,
  formatVnDateTime,
} from '@/lib/formatters';
import { useTitleCatalog } from '@/lib/catalog';
import { API_BASE_URL, type ActionType, type ConversationThread, type MessageItem, type WSMessage } from '../types';
import PlatformLogo from './PlatformLogo';

interface ConversationsViewProps {
  inbox: WSMessage[];
}

type ThreadScopeFilter = 'all' | 'multi' | 'escalate' | 'post';
type SendMode = 'viewer' | 'admin';

interface PendingSend {
  conversationId: string;
  text: string;
  mode: SendMode;
  existingMessageIds: Set<string>;
}

function getMessageTimeKey(m: MessageItem): string {
  return formatIsoVnTimestamp(
    m.metadata?.created_at || m.created_at || m.timestamp || m.received_at || '',
  );
}

function mergeEventIntoThread(thread: ConversationThread, evt: MessageItem): ConversationThread {
  const normalized: MessageItem = {
    ...evt,
    raw_text: evt.raw_text ?? evt.text ?? '',
  };
  const nextMessages = [
    ...thread.messages.filter((m) => m.message_id !== normalized.message_id),
    normalized,
  ].sort((a, b) => getMessageTimeKey(a).localeCompare(getMessageTimeKey(b)));

  const distinctUsers = new Set(
    nextMessages
      .filter((m) => m.intent !== 'human_support_reply' && m.user_id)
      .map((m) => m.user_id as string),
  );

  return {
    ...thread,
    film_id: thread.film_id || normalized.metadata?.film_id || null,
    user_count: distinctUsers.size,
    message_count: nextMessages.length,
    reply_count: nextMessages.filter((m) => m.action === 'reply').length,
    escalate_count: nextMessages.filter((m) => m.action === 'escalate').length,
    ignore_count: nextMessages.filter((m) => m.action === 'ignore').length,
    messages: nextMessages,
  };
}

function getThreadTitle(thread: ConversationThread): string {
  const isPostThread = thread.conversation_id.toUpperCase().startsWith('POST') || (thread.user_count ?? 1) > 1;
  return isPostThread
    ? formatConversationLabel(thread.conversation_id)
    : formatViewerName(thread.user_id);
}

export default function ConversationsView({ inbox }: ConversationsViewProps) {
  const { resolveFilmTitle, resolveSourceTitle } = useTitleCatalog();
  const [threads, setThreads] = useState<ConversationThread[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [activeThread, setActiveThread] = useState<ConversationThread | null>(null);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [scopeFilter, setScopeFilter] = useState<ThreadScopeFilter>('all');
  const [channelFilter, setChannelFilter] = useState<'all' | 'facebook' | 'youtube' | 'tiktok'>('all');
  const [caseActionFilter, setCaseActionFilter] = useState<'all' | ActionType>('all');
  const [openTraceIds, setOpenTraceIds] = useState<Record<string, boolean>>({});
  const [citationPreview, setCitationPreview] = useState<{
    msgId: string;
    source_uri: string;
    table: string;
    title: string;
    content: string;
    valid_from: string;
    valid_to: string;
  } | null>(null);

  const handlePreviewCitation = async (msgId: string, rawSource: string) => {
    const uri = rawSource.startsWith('kb://') ? rawSource : `kb://lumaplay/${rawSource}`;
    if (citationPreview && citationPreview.msgId === msgId && citationPreview.source_uri === uri) {
      setCitationPreview(null);
      return;
    }
    const cleanId = uri.replace('kb://lumaplay/', '');
    try {
      const res = await apiFetch(`${API_BASE_URL}/api/kb/source/${encodeURIComponent(cleanId)}`);
      if (res.ok) {
        const data = await res.json();
        setCitationPreview({ msgId, ...data });
      } else {
        toast.info(`Không tìm thấy nội dung chi tiết cho ${uri}`);
      }
    } catch {
      toast.error('Không thể tải nội dung trích dẫn');
    }
  };
  const [chatDrafts, setChatDrafts] = useState<Record<string, string>>({});
  const [sendMode, setSendMode] = useState<SendMode>('viewer');
  const [pendingSend, setPendingSend] = useState<PendingSend | null>(null);
  const [liveHits, setLiveHits] = useState<Record<string, number>>({});
  const [highlightedMsgId, setHighlightedMsgId] = useState<string | null>(null);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const chatHistoryRef = useRef<HTMLDivElement>(null);
  const sendTargetRef = useRef<string | null>(null);
  const viewerRetryRef = useRef<{ conversationId: string; text: string; requestId: string; timestamp: string } | null>(null);
  const chatInput = selectedId ? chatDrafts[selectedId] || '' : '';

  // Keep latest selection & filters in refs so incoming WS events never jump or replay on selection change
  const selectedIdRef = useRef<string | null>(selectedId);
  selectedIdRef.current = selectedId;
  const filtersRef = useRef({ debouncedSearch, scopeFilter, channelFilter });
  filtersRef.current = { debouncedSearch, scopeFilter, channelFilter };
  const seenSocket = useRef(0);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  const fetchThreads = useCallback(async () => {
    try {
      const params = new URLSearchParams({ limit: '100' });
      if (debouncedSearch) params.set('q', debouncedSearch);
      if (channelFilter !== 'all') params.set('channel', channelFilter);
      if (scopeFilter === 'multi') params.set('multi_turn_only', 'true');
      if (scopeFilter === 'post') params.set('post_only', 'true');
      if (scopeFilter === 'escalate') params.set('action', 'escalate');

      const res = await apiFetch(`${API_BASE_URL}/api/conversations?${params.toString()}`);
      if (res.ok) {
        const data: ConversationThread[] = await res.json();
        setThreads(data);
        const currentSelected = selectedIdRef.current;
        if (!currentSelected && data.length > 0) {
          setSelectedId(data[0].conversation_id);
          setActiveThread(data[0]);
        } else if (currentSelected) {
          const matched = data.find((t) => t.conversation_id === currentSelected);
          if (matched) {
            setActiveThread(matched);
          }
        }
      }
    } catch (err) {
      console.error('Failed to fetch conversations:', err);
    }
  }, [debouncedSearch, channelFilter, scopeFilter]);

  useEffect(() => {
    void fetchThreads();
  }, [fetchThreads]);

  useEffect(() => {
    if (inbox.length < seenSocket.current) seenSocket.current = 0;
    const fresh = inbox.slice(seenSocket.current);
    seenSocket.current = inbox.length;
    for (const lastMessage of fresh) {
    if (lastMessage.type !== 'new_event' || !lastMessage.data || Array.isArray(lastMessage.data)) continue;

    const evt = lastMessage.data as MessageItem;
    const convId = evt.conversation_id || evt.message_id;
    const currentSelected = selectedIdRef.current;
    const { debouncedSearch: qFilter, scopeFilter: sFilter, channelFilter: cFilter } = filtersRef.current;

    // If the incoming event belongs to the thread the user is currently reading, append in place
    if (currentSelected && convId === currentSelected) {
      setActiveThread((prev) => (prev && prev.conversation_id === convId ? mergeEventIntoThread(prev, evt) : prev));
    }

    if (cFilter !== 'all' && !(evt.channel || '').toLowerCase().includes(cFilter)) {
      continue;
    }
    if (sFilter === 'post' && !convId.toUpperCase().startsWith('POST')) {
      continue;
    }

    let existed = false;
    setThreads((prev) => {
      const idx = prev.findIndex((t) => t.conversation_id === convId);
      let nextList: ConversationThread[];
      if (idx >= 0) {
        existed = true;
        const updated = mergeEventIntoThread(prev[idx], evt);
        const rest = prev.filter((t) => t.conversation_id !== convId);
        nextList = [updated, ...rest];
      } else {
        if (qFilter || sFilter === 'multi' || (sFilter === 'escalate' && evt.action !== 'escalate')) {
          return prev;
        }
        const created = mergeEventIntoThread(
          {
            conversation_id: convId,
            user_id: evt.user_id,
            channel: evt.channel,
            film_id: evt.metadata?.film_id ?? null,
            messages: [],
          },
          evt,
        );
        nextList = [created, ...prev];
      }

      if (nextList.length <= 120) {
        return nextList;
      }
      // Never evict the currently selected thread from the sidebar list
      const capped = nextList.slice(0, 120);
      if (currentSelected && !capped.some((t) => t.conversation_id === currentSelected)) {
        const pinned = nextList.find((t) => t.conversation_id === currentSelected);
        if (pinned) {
          return [...capped.slice(0, 119), pinned];
        }
      }
      return capped;
    });

    if (!existed && !qFilter) {
      void apiFetch(`${API_BASE_URL}/api/conversations/${encodeURIComponent(convId)}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((fullThread: ConversationThread | null) => {
          if (!fullThread) return;
          setThreads((prev) => {
            const idx = prev.findIndex((t) => t.conversation_id === convId);
            if (idx < 0) return prev;
            const copy = [...prev];
            copy[idx] = fullThread;
            return copy;
          });
          if (selectedIdRef.current === convId) {
            setActiveThread(fullThread);
          }
        })
        .catch(() => {});
    }

    if (convId !== currentSelected) {
      setLiveHits((prev) => ({ ...prev, [convId]: (prev[convId] || 0) + 1 }));
    }
    }
  }, [inbox]);

  const handleSelectThread = (thread: ConversationThread) => {
    const convId = thread.conversation_id;
    setSelectedId(convId);
    setActiveThread(thread);
    setCaseActionFilter('all');
    setLiveHits((prev) => {
      if (!prev[convId]) return prev;
      const next = { ...prev };
      delete next[convId];
      return next;
    });
    if (thread.messages.length > 0) {
      void apiFetch(`${API_BASE_URL}/api/conversations/${encodeURIComponent(convId)}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((fullThread: ConversationThread | null) => {
          if (fullThread && selectedIdRef.current === convId) {
            setActiveThread(fullThread);
          }
        })
        .catch(() => {});
    }
  };

  const handleNewThread = () => {
    const newConvId = `CONV_LIVE_${Date.now().toString().slice(-4)}`;
    const draftThread: ConversationThread = {
      conversation_id: newConvId,
      user_id: `SOC${Math.floor(1000 + Math.random() * 9000)}`,
      channel: 'youtube',
      film_id: null,
      user_count: 1,
      message_count: 0,
      reply_count: 0,
      escalate_count: 0,
      ignore_count: 0,
      messages: [],
    };
    setSelectedId(newConvId);
    setActiveThread(draftThread);
    setCaseActionFilter('all');
    setThreads((prev) => [draftThread, ...prev]);
  };

  const handleSendMessage = async (e: FormEvent) => {
    e.preventDefault();
    const text = chatInput.trim();
    if (!text || !activeThread || sendTargetRef.current) return;
    const targetConvId = activeThread.conversation_id;
    const retry = viewerRetryRef.current;
    const request = sendMode === 'viewer'
      ? retry?.conversationId === targetConvId && retry.text === text
        ? retry
        : { conversationId: targetConvId, text, requestId: crypto.randomUUID(), timestamp: new Date().toISOString() }
      : null;
    if (request) viewerRetryRef.current = request;
    sendTargetRef.current = targetConvId;
    setPendingSend({
      conversationId: targetConvId,
      text,
      mode: sendMode,
      existingMessageIds: new Set(activeThread.messages.map((message) => message.message_id)),
    });
    setCaseActionFilter('all');
    setChatDrafts((prev) => ({ ...prev, [targetConvId]: '' }));

    try {
      const res = await apiFetch(`${API_BASE_URL}/api/chat/send`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          conversation_id: targetConvId,
          text,
          mode: sendMode,
          film_id: activeThread.film_id || '',
          question_time: request?.timestamp ?? new Date().toISOString(),
          request_id: request?.requestId,
          platform: activeThread.channel || 'youtube',
        }),
      });
      if (!res.ok) throw new Error(`Gửi tin nhắn thất bại (${res.status})`);

      const message: MessageItem = await res.json();
      if (request) viewerRetryRef.current = null;
      setActiveThread((thread) =>
        thread?.conversation_id === targetConvId ? mergeEventIntoThread(thread, message) : thread,
      );
      setThreads((prev) => prev.map((thread) =>
        thread.conversation_id === targetConvId ? mergeEventIntoThread(thread, message) : thread,
      ));
    } catch {
      setChatDrafts((prev) => ({ ...prev, [targetConvId]: prev[targetConvId] || text }));
      toast.error('Không gửi được tin nhắn. Vui lòng thử lại.');
    } finally {
      setPendingSend(null);
    }
  };

  const scrollToMessage = (targetId: string) => {
    const el = messageRefs.current[targetId];
    if (!el) {
      toast.info(`Tin gốc ${targetId} nằm ở lượt trước đó ngoài phạm vi hiển thị`);
      return;
    }
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setHighlightedMsgId(targetId);
    window.setTimeout(() => setHighlightedMsgId((cur) => (cur === targetId ? null : cur)), 1800);
  };

  const visibleMessages = activeThread
    ? activeThread.messages.filter((m) => caseActionFilter === 'all' || m.action === caseActionFilter)
    : [];
  const pendingForThread = pendingSend?.conversationId === activeThread?.conversation_id ? pendingSend : null;
  // The persisted turn may arrive over WebSocket before the POST response.
  const showPending = pendingForThread && !visibleMessages.some((message) => {
    if (pendingForThread.existingMessageIds.has(message.message_id)) return false;
    if (pendingForThread.mode === 'admin') {
      return message.intent === 'human_support_reply' && message.reply_text === pendingForThread.text;
    }
    return message.user_id === 'SOC_DEMO_ANON' && message.message_id.startsWith('DEMO_') &&
      (message.raw_text || message.text) === pendingForThread.text;
  });

  useLayoutEffect(() => {
    const history = chatHistoryRef.current;
    if (history && sendTargetRef.current && activeThread?.conversation_id === sendTargetRef.current) {
      history.scrollTop = history.scrollHeight;
    }
    if (!pendingSend) sendTargetRef.current = null;
  }, [activeThread, pendingSend]);

  const threadHasContext = Boolean(
    activeThread &&
      (activeThread.messages.length > 1 ||
        activeThread.messages.some((m) => Boolean(m.metadata?.parent_message_id))),
  );

  return (
    <Card className="border-border shadow-sm overflow-hidden h-[calc(100vh-11rem)] min-h-[560px] flex flex-col lg:flex-row">
      {/* Column 1: Conversations List + Filters */}
      <div className="w-full lg:w-[22rem] border-b lg:border-b-0 lg:border-r border-border flex flex-col bg-card shrink-0">
        <div className="p-3.5 space-y-2.5 border-b border-border">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold tracking-tight">Hội thoại ({threads.length})</h2>
              <p className="text-[11px] text-muted-foreground">Tự động gom &amp; cập nhật theo mã hội thoại</p>
            </div>
            <Button
              type="button"
              size="icon-sm"
              variant="outline"
              onClick={handleNewThread}
              title="Tạo hội thoại mới"
            >
              <Plus size={14} />
            </Button>
          </div>

          <div className="relative">
            <Search className="absolute left-2.5 top-2.5 text-muted-foreground" size={14} />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Tìm mã bài viết, khán giả, nội dung..."
              className="h-8 pl-8 text-xs"
            />
          </div>

          <div className="flex flex-wrap gap-1">
            {(
              [
                { id: 'all', label: 'Tất cả' },
                { id: 'multi', label: 'Nhiều lượt (≥2)' },
                { id: 'escalate', label: 'Có hỗ trợ' },
                { id: 'post', label: 'Bài viết' },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setScopeFilter(opt.id)}
                className={`px-2 py-1 rounded text-[11px] font-medium border transition ${
                  scopeFilter === opt.id
                    ? 'bg-primary text-primary-foreground border-primary'
                    : 'bg-muted/40 text-muted-foreground border-border hover:text-foreground'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1">
            {(
              [
                { id: 'all', label: 'Mọi kênh' },
                { id: 'facebook', label: 'Facebook' },
                { id: 'youtube', label: 'YouTube' },
                { id: 'tiktok', label: 'TikTok' },
              ] as const
            ).map((ch) => (
              <button
                key={ch.id}
                type="button"
                onClick={() => setChannelFilter(ch.id)}
                className={`px-2 py-0.5 rounded text-[10px] font-medium transition ${
                  channelFilter === ch.id
                    ? 'bg-background text-foreground shadow-sm border border-border'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {ch.label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex-1 overflow-y-auto divide-y divide-border/60">
          {threads.map((thread) => {
            const latest = thread.messages[thread.messages.length - 1];
            const isSelected = activeThread?.conversation_id === thread.conversation_id;
            const timeDisplay = formatVnDateTime(
              latest?.metadata?.created_at || latest?.created_at || latest?.timestamp,
            );
            const msgCount = thread.message_count ?? thread.messages.length;
            const userCount = thread.user_count ?? 1;
            const escCount = thread.escalate_count ?? thread.messages.filter((m) => m.action === 'escalate').length;
            const liveHit = liveHits[thread.conversation_id] || 0;

            return (
              <button
                key={thread.conversation_id}
                type="button"
                onClick={() => handleSelectThread(thread)}
                className={`w-full text-left px-3.5 py-3 flex items-start gap-3 transition-colors ${
                  isSelected ? 'bg-muted/80' : 'hover:bg-muted/40'
                }`}
              >
                <PlatformLogo channel={thread.channel} />

                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium truncate">
                      {getThreadTitle(thread)}
                    </span>
                    {liveHit > 0 && (
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 font-mono text-[10px] font-semibold shrink-0">
                        +{liveHit}
                      </span>
                    )}
                  </div>

                  {timeDisplay && (
                    <p className="text-[10px] font-mono text-muted-foreground truncate mt-0.5">
                      {timeDisplay}
                    </p>
                  )}

                  <div className="flex items-center gap-1 text-xs text-muted-foreground mt-0.5">
                    {latest?.action === 'reply' && (
                      <CheckCheck size={13} className="text-blue-500 shrink-0" />
                    )}
                    <p className="truncate">
                      {latest?.raw_text || latest?.text || latest?.reply_text || 'Hội thoại mới'}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 mt-1 text-[10px] font-mono text-muted-foreground">
                    <span>{msgCount} case</span>
                    {userCount > 1 && <span>• {userCount} khán giả</span>}
                    {thread.film_id && <span>• {resolveFilmTitle(thread.film_id)}</span>}
                    {escCount > 0 && (
                      <span className="text-amber-600 dark:text-amber-400 font-semibold">
                        • {escCount} chờ hỗ trợ
                      </span>
                    )}
                  </div>
                </div>
              </button>
            );
          })}
          {threads.length === 0 && (
            <p className="text-xs text-muted-foreground text-center py-10">
              Không có hội thoại nào khớp bộ lọc.
            </p>
          )}
        </div>
      </div>

      {/* Column 2: Active Conversation Thread (pinned independently so incoming events never switch threads) */}
      <div className="flex-1 flex flex-col min-w-0 bg-background">
        {activeThread ? (
          <>
            <div className="px-5 py-3 border-b border-border flex flex-wrap items-center justify-between gap-3 bg-card">
              <div className="flex items-center gap-3">
                <PlatformLogo channel={activeThread.channel} />
                <div>
                  <p className="text-sm font-semibold flex flex-wrap items-center gap-2">
                    <span>{getThreadTitle(activeThread)}</span>
                    <span className="text-xs font-normal text-muted-foreground">
                      • {formatPlatformName(activeThread.channel)}
                    </span>
                    {(activeThread.user_count ?? 1) > 1 && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-normal text-muted-foreground">
                        <Users size={12} /> {activeThread.user_count} khán giả
                      </span>
                    )}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {formatConversationLabel(activeThread.conversation_id)}
                    {activeThread.film_id ? ` • ${resolveFilmTitle(activeThread.film_id)}` : ''}
                    {` • ${activeThread.messages.length} case trong luồng`}
                    {threadHasContext ? ' • Có ngữ cảnh nối tiếp M3' : ''}
                  </p>
                </div>
              </div>

              <div className="flex rounded-md border border-border bg-muted/40 p-0.5">
                {(
                  [
                    { id: 'all', label: `Tất cả (${activeThread.messages.length})` },
                    { id: 'reply', label: 'Tự trả lời' },
                    { id: 'escalate', label: 'Chờ hỗ trợ' },
                    { id: 'ignore', label: 'Bỏ qua' },
                  ] as const
                ).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setCaseActionFilter(item.id)}
                    className={`px-2 py-1 rounded text-[11px] font-medium transition ${
                      caseActionFilter === item.id
                        ? 'bg-background text-foreground shadow-sm'
                        : 'text-muted-foreground hover:text-foreground'
                    }`}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div ref={chatHistoryRef} className="flex-1 overflow-y-auto p-5 space-y-5">
              {visibleMessages.map((m, idx) => {
                const isAdminMsg = m.intent === 'human_support_reply';
                const confPct = Math.round((m.confidence || 0) * 100);
                const parentId = m.metadata?.parent_message_id;
                const isHighlighted = highlightedMsgId === m.message_id;
                const isTraceOpen = Boolean(openTraceIds[m.message_id]);
                const traceSteps =
                  m.metadata?.trace_steps && m.metadata.trace_steps.length > 0
                    ? m.metadata.trace_steps
                    : [
                        `Đầu vào: "${(m.raw_text || m.text || '').slice(0, 70)}"`,
                        `Ngữ cảnh M3: ${parentId ? 'Nối tiếp hội thoại trước đó' : 'Câu hỏi độc lập'}`,
                        `Truy xuất RAG: ${m.rag_sources.length > 0 ? m.rag_sources.map((s) => resolveSourceTitle(s)).join(', ') : 'Không tìm thấy nguồn phù hợp'}`,
                        `Guardrails & Kết quả: ${formatAction(m.action)} • Độ tin cậy ${confPct}% (${m.latency_ms || 0}ms)`,
                      ];

                return (
                  <div
                    key={m.message_id}
                    ref={(el) => {
                      messageRefs.current[m.message_id] = el;
                    }}
                    className={`space-y-2.5 rounded-xl p-2 -mx-2 transition-colors ${
                      isHighlighted ? 'bg-blue-500/10 ring-1 ring-blue-500/40' : ''
                    }`}
                  >
                    {!isAdminMsg && (m.raw_text || m.text) && (
                      <div className="flex flex-col items-start gap-1">
                        <div className="flex flex-wrap items-center gap-2 px-1 text-[11px]">
                          <span className="font-semibold text-foreground">
                            {formatViewerName(m.user_id)}
                          </span>
                          <span className="text-muted-foreground">Tin nhắn #{idx + 1}</span>
                          {parentId && (
                            <button
                              type="button"
                              onClick={() => scrollToMessage(parentId)}
                              className="inline-flex items-center gap-1 text-blue-600 dark:text-blue-400 hover:underline"
                            >
                              <CornerDownRight size={11} /> Trả lời tin nhắn trước
                            </button>
                          )}
                        </div>
                        <div className="max-w-[78%] rounded-2xl rounded-tl-sm bg-muted px-4 py-2.5 text-sm text-foreground">
                          {m.raw_text || m.text}
                        </div>
                        <span className="text-[11px] font-mono text-muted-foreground flex items-center gap-1 px-1">
                          <Clock size={10} /> {formatVnDateTime(m.metadata?.created_at || m.created_at || m.timestamp)}
                        </span>
                      </div>
                    )}

                    <div className="flex flex-col items-end gap-1.5">
                      {m.action === 'ignore' ? (
                        <div className="max-w-[78%] rounded-2xl rounded-tr-sm border border-border bg-muted/40 px-4 py-2 text-xs text-muted-foreground italic">
                          Đã bỏ qua tự động (spam / cảm thán không cần phản hồi)
                        </div>
                      ) : m.action === 'escalate' ? (
                        <div className="max-w-[78%] rounded-2xl rounded-tr-sm border border-amber-500/40 bg-amber-500/10 px-4 py-2.5 text-sm text-foreground">
                          {m.reply_text || 'Thiếu bằng chứng còn hiệu lực — Đã chuyển nhân viên hỗ trợ'}
                        </div>
                      ) : (
                        <div className="max-w-[78%] rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                          {m.reply_text || 'Đang soạn phản hồi...'}
                        </div>
                      )}

                      <div className="flex flex-wrap justify-end items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground max-w-[85%]">
                        {isAdminMsg ? (
                          <span className="font-mono">
                            Gửi bởi nhân viên hỗ trợ • {formatVnDateTime(m.metadata?.created_at || m.created_at || m.timestamp)}
                          </span>
                        ) : (
                          <>
                            <span className="flex flex-wrap items-center gap-1.5 font-mono text-blue-600 dark:text-blue-400">
                              <span>Nguồn:</span>
                              {m.rag_sources.length > 0 ? (
                                m.rag_sources.map((src) => {
                                  const uri = src.startsWith('kb://') ? src : `kb://lumaplay/${src}`;
                                  return (
                                    <button
                                      key={uri}
                                      type="button"
                                      onClick={() => handlePreviewCitation(m.message_id, uri)}
                                      className="inline-flex items-center gap-1 underline decoration-dotted hover:text-blue-800 dark:hover:text-blue-300"
                                      title={`Nhấn để xem nội dung nguồn: ${resolveSourceTitle(uri)}`}
                                    >
                                      <BookOpen size={11} />
                                      {resolveSourceTitle(uri)}
                                    </button>
                                  );
                                })
                              ) : (
                                <span className="text-muted-foreground">Chưa có nguồn</span>
                              )}
                            </span>
                            <span
                              className={`font-mono font-medium ${
                                confPct >= 80
                                  ? 'text-emerald-600 dark:text-emerald-400'
                                  : 'text-rose-600 dark:text-rose-400'
                              }`}
                            >
                              Độ tin cậy: {confPct}%
                            </span>
                            <button
                              type="button"
                              onClick={() =>
                                setOpenTraceIds((prev) => ({
                                  ...prev,
                                  [m.message_id]: !prev[m.message_id],
                                }))
                              }
                              className="inline-flex items-center gap-1 text-foreground/80 hover:text-foreground underline decoration-dotted"
                            >
                              <GitBranch size={11} /> {isTraceOpen ? 'Ẩn truy vết' : 'Xem truy vết'}
                            </button>
                            {parentId && (
                              <span className="text-blue-600 dark:text-blue-400">
                                Có ngữ cảnh nối tiếp
                              </span>
                            )}
                            <span
                              className={`font-medium ${
                                m.action === 'escalate'
                                  ? 'text-amber-600 dark:text-amber-400'
                                  : m.action === 'reply'
                                    ? 'text-emerald-600 dark:text-emerald-400'
                                    : ''
                              }`}
                            >
                              {m.intent === 'feedback_positive' ? 'Đã ghi nhận lời khen'
                                : m.intent === 'feedback_review' ? 'Đã ghi nhận nhận xét'
                                : m.intent === 'clarification' ? 'Hỏi lại làm rõ'
                                : formatAction(m.action)}
                            </span>
                            {m.metadata?.generation_mode && (
                              <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-muted text-foreground">
                                {m.metadata.generation_mode}
                              </span>
                            )}
                          </>
                        )}
                      </div>

                      {!isAdminMsg && citationPreview?.msgId === m.message_id && (
                        <div className="max-w-[82%] rounded-xl border border-blue-500/30 bg-blue-500/5 p-3 text-xs space-y-1.5 text-left">
                          <div className="flex items-center justify-between gap-3">
                            <span className="font-mono font-semibold text-blue-600 dark:text-blue-400">
                              {citationPreview.source_uri} ({citationPreview.table})
                            </span>
                            <button
                              type="button"
                              onClick={() => setCitationPreview(null)}
                              className="text-muted-foreground hover:text-foreground"
                            >
                              <X size={13} />
                            </button>
                          </div>
                          <p className="font-medium text-foreground">{citationPreview.title}</p>
                          <p className="text-muted-foreground leading-relaxed">{citationPreview.content}</p>
                          {(citationPreview.valid_from || citationPreview.valid_to) && (
                            <p className="font-mono text-[11px] text-muted-foreground">
                              Hiệu lực: {citationPreview.valid_from || 'Mọi lúc'} → {citationPreview.valid_to || 'Hiện tại'}
                            </p>
                          )}
                        </div>
                      )}

                      {!isAdminMsg && isTraceOpen && (
                        <div className="max-w-[82%] rounded-xl border border-border bg-muted/40 p-3 text-xs space-y-1.5 text-left">
                          <p className="font-semibold text-foreground flex items-center gap-1.5">
                            <GitBranch size={12} /> Luồng truy vết xử lý AI ({m.latency_ms || 0}ms)
                          </p>
                          <ol className="space-y-1 pl-4 list-decimal text-muted-foreground">
                            {traceSteps.map((step, i) => (
                              <li key={i} className="leading-snug">{step}</li>
                            ))}
                          </ol>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
              {showPending && (
                <div className="space-y-2.5 rounded-xl p-2 -mx-2">
                  {pendingForThread.mode === 'viewer' && (
                    <div className="flex flex-col items-start gap-1">
                      <span className="px-1 text-[11px] font-semibold text-foreground">Khán giả giả lập</span>
                      <div className="max-w-[78%] break-words rounded-2xl rounded-tl-sm bg-muted px-4 py-2.5 text-sm text-foreground">
                        {pendingForThread.text}
                      </div>
                    </div>
                  )}
                  <div className="flex flex-col items-end gap-1.5">
                    {pendingForThread.mode === 'admin' && (
                      <div className="max-w-[78%] break-words rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                        {pendingForThread.text}
                      </div>
                    )}
                    <div role="status" className="flex items-center gap-2 rounded-2xl rounded-tr-sm border border-border bg-muted/40 px-4 py-2 text-xs text-muted-foreground">
                      <LoaderCircle size={14} className="motion-safe:animate-spin" aria-hidden="true" />
                      {pendingForThread.mode === 'viewer' ? 'AI đang trả lời…' : 'Đang gửi phản hồi…'}
                    </div>
                  </div>
                </div>
              )}
              {visibleMessages.length === 0 && !showPending && (
                <p className="text-xs text-muted-foreground text-center py-12">
                  {activeThread.messages.length === 0
                    ? 'Nhập câu hỏi bên dưới để bắt đầu hội thoại LumaPlay mới.'
                    : 'Không có case nào khớp bộ lọc trạng thái trong hội thoại này.'}
                </p>
              )}
            </div>

            <form
              onSubmit={handleSendMessage}
              className="p-3.5 border-t border-border bg-card flex flex-wrap items-center gap-2"
            >
              <div className="flex rounded-md border border-border bg-muted/40 p-0.5 shrink-0">
                <button
                  type="button"
                  onClick={() => setSendMode('viewer')}
                  className={`px-2.5 py-1 rounded text-[11px] font-medium transition ${
                    sendMode === 'viewer'
                      ? 'bg-background text-foreground shadow-sm'
                      : 'text-muted-foreground'
                  }`}
                >
                  Giả lập khán giả
                </button>
                <button
                  type="button"
                  onClick={() => setSendMode('admin')}
                  className={`px-2.5 py-1 rounded text-[11px] font-medium transition ${
                    sendMode === 'admin'
                      ? 'bg-background text-foreground shadow-sm'
                      : 'text-muted-foreground'
                  }`}
                >
                  Nhân viên hỗ trợ
                </button>
              </div>

              <Input
                value={chatInput}
                onChange={(e) => {
                  const text = e.currentTarget.value;
                  setChatDrafts((prev) => ({ ...prev, [activeThread.conversation_id]: text }));
                }}
                placeholder={
                  sendMode === 'viewer'
                    ? 'Nhập câu hỏi nối tiếp (vd: Thế tập đó chiếu kênh nào?)...'
                    : 'Nhập phản hồi thủ công gửi cho khán giả...'
                }
                className="flex-1 h-9 text-sm"
              />

              <Button type="submit" size="sm" className="h-9 px-4" disabled={Boolean(pendingSend) || !chatInput.trim()}>
                <Send size={14} className="mr-1.5" /> Gửi
              </Button>
            </form>
          </>
        ) : (
          <div className="flex-1 flex items-center justify-center text-sm text-muted-foreground">
            Chọn một hội thoại bên trái để xem chi tiết.
          </div>
        )}
      </div>
    </Card>
  );
}
