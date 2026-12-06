import { useEffect, useState, type FormEvent } from 'react';
import { CheckCheck, Clock, Plus, Search, Send } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  formatAction,
  formatConversationLabel,
  formatPlatformName,
  formatViewerName,
} from '@/lib/formatters';
import { API_BASE_URL, type ConversationThread, type WSMessage } from '../types';
import PlatformLogo from './PlatformLogo';

interface ConversationsViewProps {
  lastMessage: WSMessage | null;
}

function formatTimeShort(ts?: string | null): string {
  if (!ts) return '';
  const match = ts.match(/(\d{2}:\d{2})/);
  return match ? match[1] : ts.slice(0, 10);
}

export default function ConversationsView({ lastMessage }: ConversationsViewProps) {
  const [threads, setThreads] = useState<ConversationThread[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [chatInput, setChatInput] = useState('');
  const [sendMode, setSendMode] = useState<'viewer' | 'admin'>('viewer');
  const [sending, setSending] = useState(false);

  const fetchThreads = async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/api/conversations?limit=60`);
      if (res.ok) {
        const data: ConversationThread[] = await res.json();
        setThreads(data);
        if (!selectedId && data.length > 0) {
          setSelectedId(data[0].conversation_id);
        }
      }
    } catch (err) {
      console.error('Failed to fetch conversations:', err);
    }
  };

  useEffect(() => {
    fetchThreads();
  }, []);

  useEffect(() => {
    if (lastMessage?.type !== 'new_event') return;
    const timer = window.setTimeout(() => {
      void fetchThreads();
    }, 400);
    return () => window.clearTimeout(timer);
  }, [lastMessage]);

  const filtered = threads.filter((t) => {
    if (!search) return true;
    const q = search.toLowerCase();
    return (
      formatViewerName(t.user_id).toLowerCase().includes(q) ||
      formatConversationLabel(t.conversation_id).toLowerCase().includes(q) ||
      (t.film_id || '').toLowerCase().includes(q) ||
      t.messages.some((m) => (m.raw_text || m.text || '').toLowerCase().includes(q))
    );
  });

  const activeThread =
    filtered.find((t) => t.conversation_id === selectedId) ?? filtered[0] ?? null;

  const handleNewThread = () => {
    const newConvId = `CONV_LIVE_${Date.now().toString().slice(-4)}`;
    setSelectedId(newConvId);
    setThreads((prev) => [
      {
        conversation_id: newConvId,
        user_id: `SOC${Math.floor(1000 + Math.random() * 9000)}`,
        channel: 'youtube',
        film_id: 'FILM001',
        messages: [],
      },
      ...prev,
    ]);
  };

  const handleSendMessage = async (e: FormEvent) => {
    e.preventDefault();
    if (!chatInput.trim() || !activeThread) return;
    setSending(true);
    const latestTurn = activeThread.messages[activeThread.messages.length - 1];
    const threadTime =
      latestTurn?.metadata?.created_at ||
      latestTurn?.created_at ||
      latestTurn?.timestamp ||
      '2026-09-28 16:15:32';
    try {
      const res = await fetch(`${API_BASE_URL}/api/chat/send`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          conversation_id: activeThread.conversation_id,
          text: chatInput.trim(),
          mode: sendMode,
          film_id: activeThread.film_id || '',
          question_time: threadTime,
          platform: activeThread.channel || 'youtube',
        }),
      });
      if (res.ok) {
        setChatInput('');
        await fetchThreads();
        toast.success(
          sendMode === 'admin'
            ? 'Đã gửi phản hồi từ nhân viên hỗ trợ'
            : 'Trợ lý AI đã trả lời câu hỏi nối tiếp',
        );
      } else {
        toast.error('Gửi tin nhắn thất bại');
      }
    } finally {
      setSending(false);
    }
  };

  const threadHasContext = Boolean(
    activeThread &&
      (activeThread.messages.length > 1 ||
        activeThread.messages.some((m) => Boolean(m.metadata?.parent_message_id))),
  );

  return (
    <Card className="border-border shadow-sm overflow-hidden h-[calc(100vh-11rem)] min-h-[560px] flex flex-col lg:flex-row">
      {/* Column 2: Chats List */}
      <div className="w-full lg:w-80 border-b lg:border-b-0 lg:border-r border-border flex flex-col bg-card shrink-0">
        <div className="p-4 space-y-3 border-b border-border">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold tracking-tight">Hội thoại</h2>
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
              placeholder="Tìm kiếm hội thoại..."
              className="h-8 pl-8 text-xs"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto divide-y divide-border/60">
          {filtered.map((thread) => {
            const latest = thread.messages[thread.messages.length - 1];
            const isSelected = activeThread?.conversation_id === thread.conversation_id;
            const timeStr = formatTimeShort(latest?.metadata?.created_at || latest?.created_at);

            return (
              <button
                key={thread.conversation_id}
                type="button"
                onClick={() => setSelectedId(thread.conversation_id)}
                className={`w-full text-left px-4 py-3 flex items-start gap-3 transition-colors ${
                  isSelected ? 'bg-muted/80' : 'hover:bg-muted/40'
                }`}
              >
                <PlatformLogo channel={thread.channel} />

                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-medium truncate">
                      {formatViewerName(thread.user_id)}
                    </span>
                    <span className="text-[11px] font-mono text-muted-foreground shrink-0">
                      {timeStr}
                    </span>
                  </div>
                  <div className="flex items-center gap-1 text-xs text-muted-foreground mt-0.5">
                    {latest?.action === 'reply' && (
                      <CheckCheck size={13} className="text-blue-500 shrink-0" />
                    )}
                    <p className="truncate">
                      {latest?.raw_text || latest?.text || latest?.reply_text || 'Hội thoại mới'}
                    </p>
                  </div>
                </div>
              </button>
            );
          })}
          {filtered.length === 0 && (
            <p className="text-xs text-muted-foreground text-center py-10">
              Chưa có hội thoại nào.
            </p>
          )}
        </div>
      </div>

      {/* Column 3: Active Chat Thread */}
      <div className="flex-1 flex flex-col min-w-0 bg-background">
        {activeThread ? (
          <>
            <div className="px-5 py-3.5 border-b border-border flex flex-wrap items-center justify-between gap-3 bg-card">
              <div className="flex items-center gap-3">
                <PlatformLogo channel={activeThread.channel} />
                <div>
                  <p className="text-sm font-semibold">
                    {formatViewerName(activeThread.user_id)}{' '}
                    <span className="text-xs font-normal text-muted-foreground">
                      • Ẩn danh ({formatPlatformName(activeThread.channel)})
                    </span>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {formatConversationLabel(activeThread.conversation_id)}
                    {activeThread.film_id ? ` • Phim ${activeThread.film_id}` : ''}
                  </p>
                </div>
              </div>

              {threadHasContext && (
                <span className="text-xs font-medium text-blue-600 dark:text-blue-400">
                  ● Đã áp dụng ngữ cảnh hội thoại
                </span>
              )}
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              {activeThread.messages.map((m) => {
                const isAdminMsg = m.intent === 'human_support_reply';
                const confPct = Math.round((m.confidence || 0) * 100);
                const sourcesText =
                  m.rag_sources.length > 0
                    ? m.rag_sources
                        .map((s) => (s.startsWith('kb://') ? s : `kb://lumaplay/${s}`))
                        .join(', ')
                    : 'Chưa có nguồn';

                return (
                  <div key={m.message_id} className="space-y-3">
                    {!isAdminMsg && (m.raw_text || m.text) && (
                      <div className="flex flex-col items-start gap-1">
                        <div className="max-w-[78%] rounded-2xl rounded-tl-sm bg-muted px-4 py-2.5 text-sm text-foreground">
                          {m.raw_text || m.text}
                        </div>
                        <span className="text-[11px] font-mono text-muted-foreground flex items-center gap-1 px-1">
                          <Clock size={10} /> {m.metadata?.created_at || m.created_at || m.timestamp}
                        </span>
                      </div>
                    )}

                    <div className="flex flex-col items-end gap-1.5">
                      <div className="max-w-[78%] rounded-2xl rounded-tr-sm bg-primary px-4 py-2.5 text-sm text-primary-foreground">
                        {m.reply_text || 'Thiếu bằng chứng còn hiệu lực — Đã chuyển nhân viên hỗ trợ'}
                      </div>

                      <div className="flex flex-wrap justify-end items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground max-w-[85%]">
                        {isAdminMsg ? (
                          <span>Gửi bởi nhân viên hỗ trợ</span>
                        ) : (
                          <>
                            <span className="font-mono text-blue-600 dark:text-blue-400">
                              Nguồn: {sourcesText}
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
                            {m.metadata?.parent_message_id && (
                              <span className="text-blue-600 dark:text-blue-400">
                                Có ngữ cảnh nối tiếp
                              </span>
                            )}
                            <span>
                              {m.intent === 'clarification'
                                ? 'Hỏi lại làm rõ'
                                : formatAction(m.action)}
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
              {activeThread.messages.length === 0 && (
                <p className="text-xs text-muted-foreground text-center py-12">
                  Nhập câu hỏi bên dưới để bắt đầu hội thoại LumaPlay mới.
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
                onChange={(e) => setChatInput(e.target.value)}
                placeholder={
                  sendMode === 'viewer'
                    ? 'Nhập câu hỏi nối tiếp (vd: Thế tập đó chiếu kênh nào?)...'
                    : 'Nhập phản hồi thủ công gửi cho khán giả...'
                }
                className="flex-1 h-9 text-sm"
              />

              <Button type="submit" size="sm" className="h-9 px-4" disabled={sending || !chatInput.trim()}>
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
